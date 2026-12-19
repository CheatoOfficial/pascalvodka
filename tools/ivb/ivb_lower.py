"""
Complete static AOT instruction lowerer: Xbox Series X|S (Zen 2: AVX2, FMA, BMI1, BMI2,
ADX, LZCNT, MOVBE, SSE4A, CLZERO, MONITORX, MWAITX, CLWB, plus unmasked EVEX 128-bit
VPMIN/MAX SQ/UQ) -> Native Intel Ivy Bridge-EP (Xeon E5-2696 v2: AVX1 + SSE4.2 + POPCNT + F16C).

Per-thread scratch layout in Windows x64 TEB (reserved via TlsAlloc slots 32..47 at startup):
  gs:[0x1580] (8B)  : GPR scratch 0 (typically RAX)
  gs:[0x1588] (8B)  : GPR scratch 1 (typically RCX)
  gs:[0x1590] (8B)  : GPR scratch 2 (typically RDX)
  gs:[0x1598] (8B)  : GPR/word assembly scratch
  gs:[0x15A0] (32B) : YMM scratch 0
  gs:[0x15C0] (32B) : YMM scratch 1
  gs:[0x15E0] (32B) : YMM scratch 2
Total: 128 bytes (slots 32..47, offsets 0x1580..0x1600).
Touches ZERO stack memory (RSP never modified; .pdata unwind info remains 100% valid).
"""

import os
import sys
from typing import List, Optional, Tuple

# iced_x86 is a pip dependency here: pip install iced_x86==1.21.0
from iced_x86 import (
    BlockEncoder,
    Code,
    CpuidFeature,
    Decoder,
    Instruction,
    MemoryOperand,
    Mnemonic,
    OpKind,
    Register,
)

IVB_SUPPORTED = {
    'INTEL8086', 'INTEL8086_ONLY', 'INTEL186', 'INTEL286', 'INTEL286_ONLY',
    'INTEL386', 'INTEL386_ONLY', 'INTEL386_A0_ONLY', 'INTEL486', 'INTEL486_A_ONLY',
    'SMM', 'UMOV', 'X64', 'CYRIX_FPU', 'FPU', 'FPU287', 'FPU287XL_ONLY',
    'FPU387', 'FPU387SL_ONLY', 'CMOV', 'MMX', 'FXSR', 'SSE', 'SSE2', 'SSE3',
    'SSSE3', 'SSE4_1', 'SSE4_2', 'POPCNT', 'AES', 'PCLMULQDQ', 'AVX', 'F16C',
    'RDRAND', 'FSGSBASE', 'RDTSCP', 'LAHF_SAHF', 'CX8', 'CMPXCHG16B', 'SYSCALL',
    'MSR', 'TSC', 'XSAVE', 'XSAVEOPT', 'SMEP', 'INVPCID', 'PAUSE', 'PREFETCHW',
    'CPUID', 'SEP', 'MULTIBYTENOP', 'NOP', 'CLFSH',
}

FEAT_NAMES = {getattr(CpuidFeature, k): k for k in dir(CpuidFeature) if k.isupper()}
CODE_NAMES = {getattr(Code, k): k for k in dir(Code) if not k.startswith('_')}
MNEM_NAMES = {getattr(Mnemonic, k): k for k in dir(Mnemonic) if not k.startswith('_')}

# TEB scratch offsets (default 0x1580 = TlsSlots[32]; parametrizable for unit tests)
SCRATCH_BASE = 0x1580


def gs_mem(off: int) -> MemoryOperand:
    return MemoryOperand(Register.NONE, Register.NONE, 1, SCRATCH_BASE + off, 8, False, Register.GS)


XMM_REGS = [getattr(Register, f'XMM{i}') for i in range(16)]
YMM_REGS = [getattr(Register, f'YMM{i}') for i in range(16)]
GPR64_REGS = [
    Register.RAX, Register.RCX, Register.RDX, Register.RBX,
    Register.RSP, Register.RBP, Register.RSI, Register.RDI,
    Register.R8, Register.R9, Register.R10, Register.R11,
    Register.R12, Register.R13, Register.R14, Register.R15,
]
GPR32_REGS = [
    Register.EAX, Register.ECX, Register.EDX, Register.EBX,
    Register.ESP, Register.EBP, Register.ESI, Register.EDI,
    Register.R8D, Register.R9D, Register.R10D, Register.R11D,
    Register.R12D, Register.R13D, Register.R14D, Register.R15D,
]
GPR16_REGS = [
    Register.AX, Register.CX, Register.DX, Register.BX,
    Register.SP, Register.BP, Register.SI, Register.DI,
    Register.R8W, Register.R9W, Register.R10W, Register.R11W,
    Register.R12W, Register.R13W, Register.R14W, Register.R15W,
]
GPR8_REGS = [
    Register.AL, Register.CL, Register.DL, Register.BL,
    Register.SPL, Register.BPL, Register.SIL, Register.DIL,
    Register.R8L, Register.R9L, Register.R10L, Register.R11L,
    Register.R12L, Register.R13L, Register.R14L, Register.R15L,
]

REG_TO_VEC_IDX = {}
for _i in range(16):
    REG_TO_VEC_IDX[XMM_REGS[_i]] = _i
    REG_TO_VEC_IDX[YMM_REGS[_i]] = _i
    REG_TO_VEC_IDX[getattr(Register, f'ZMM{_i}')] = _i

REG_TO_GPR_IDX = {}
for _i in range(16):
    REG_TO_GPR_IDX[GPR64_REGS[_i]] = _i
    REG_TO_GPR_IDX[GPR32_REGS[_i]] = _i
    REG_TO_GPR_IDX[GPR16_REGS[_i]] = _i
    REG_TO_GPR_IDX[GPR8_REGS[_i]] = _i
REG_TO_GPR_IDX[Register.AH] = 0
REG_TO_GPR_IDX[Register.CH] = 1
REG_TO_GPR_IDX[Register.DH] = 2
REG_TO_GPR_IDX[Register.BH] = 3


def is_ivb_supported(insn: Instruction) -> bool:
    for f in insn.cpuid_features():
        if FEAT_NAMES.get(f) not in IVB_SUPPORTED:
            return False
    return True


def extract_mem(insn: Instruction, delta: int = 0) -> MemoryOperand:
    base = insn.memory_base
    index = insn.memory_index
    scale = insn.memory_index_scale
    disp = (insn.memory_displacement + delta) & ((1 << 64) - 1)
    seg = insn.segment_prefix
    if base == Register.RIP:
        return MemoryOperand.ctor_u64(Register.RIP, Register.NONE, 1, disp, 8, False, seg)
    if disp >= (1 << 63):
        sdisp = disp - (1 << 64)
    else:
        sdisp = disp
    if base == Register.NONE:
        dsize = 8
    else:
        dsize = 1 if sdisp != 0 else 0
    return MemoryOperand(base, index, scale, sdisp, dsize, False, seg)


def mem_uses_gpr(insn: Instruction, gpr_idx: int) -> bool:
    for r in (insn.memory_base, insn.memory_index):
        if r in REG_TO_GPR_IDX and REG_TO_GPR_IDX[r] == gpr_idx:
            return True
    return False


def pick_vec_temps(insn: Instruction, count: int) -> List[int]:
    used = set()
    for i in range(insn.op_count):
        if insn.op_kind(i) == OpKind.REGISTER:
            r = insn.op_register(i)
            if r in REG_TO_VEC_IDX:
                used.add(REG_TO_VEC_IDX[r])
    out = []
    for cand in range(15, -1, -1):
        if cand not in used:
            out.append(cand)
            if len(out) == count:
                return out
    raise RuntimeError('Not enough free vector registers')


def pick_gpr_temps(excluded_indices: set, count: int) -> List[int]:
    # Never pick RSP (4) as scratch!
    out = []
    for cand in [0, 1, 2, 8, 9, 10, 11]:
        if cand not in excluded_indices and cand != 4:
            out.append(cand)
            if len(out) == count:
                return out
    raise RuntimeError('Not enough free GPRs')


def save_ymm(idx: int, slot: int) -> Instruction:
    return Instruction.create_mem_reg(Code.VEX_VMOVUPS_YMMM256_YMM, gs_mem(0x20 + slot * 0x20), YMM_REGS[idx])


def restore_ymm(idx: int, slot: int) -> Instruction:
    return Instruction.create_reg_mem(Code.VEX_VMOVUPS_YMM_YMMM256, YMM_REGS[idx], gs_mem(0x20 + slot * 0x20))


def save_gpr(idx: int, slot: int) -> Instruction:
    return Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(slot * 8), GPR64_REGS[idx])


def restore_gpr(idx: int, slot: int) -> Instruction:
    return Instruction.create_reg_mem(Code.MOV_R64_RM64, GPR64_REGS[idx], gs_mem(slot * 8))


def save_flags_into_eax() -> List[Instruction]:
    # Caller must have already saved RAX! Captures OF in AL (0/1) and SF,ZF,AF,PF,CF in AH.
    return [
        Instruction.create_reg(Code.SETO_RM8, Register.AL),
        Instruction.create(Code.LAHF),
    ]


def restore_flags_from_eax() -> List[Instruction]:
    # Restores OF from AL (0+0x7F -> OF=0, 1+0x7F=0x80 -> OF=1) and SF,ZF,AF,PF,CF from AH!
    return [
        Instruction.create_reg_i32(Code.ADD_AL_IMM8, Register.AL, 0x7F),
        Instruction.create(Code.SAHF),
    ]


# Direct 1-to-1 AVX1 replacements with identical semantics
DIRECT_CODE_MAP = {
    'VEX_VPXOR_YMM_YMM_YMMM256': (Code.VEX_VXORPS_YMM_YMM_YMMM256, 'rrr_rrm'),
    'VEX_VPOR_YMM_YMM_YMMM256': (Code.VEX_VORPS_YMM_YMM_YMMM256, 'rrr_rrm'),
    'VEX_VPAND_YMM_YMM_YMMM256': (Code.VEX_VANDPS_YMM_YMM_YMMM256, 'rrr_rrm'),
    'VEX_VPANDN_YMM_YMM_YMMM256': (Code.VEX_VANDNPS_YMM_YMM_YMMM256, 'rrr_rrm'),
    'VEX_VEXTRACTI128_XMMM128_YMM_IMM8': (Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, 'extract128'),
    'VEX_VINSERTI128_YMM_YMM_XMMM128_IMM8': (Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, 'rrrm_u8'),
    'VEX_VPERM2I128_YMM_YMM_YMMM256_IMM8': (Code.VEX_VPERM2F128_YMM_YMM_YMMM256_IMM8, 'rrrm_u8'),
    'VEX_VBROADCASTI128_YMM_M128': (Code.VEX_VBROADCASTF128_YMM_M128, 'rm'),
    'VEX_VPMASKMOVD_YMM_YMM_M256': (Code.VEX_VMASKMOVPS_YMM_YMM_M256, 'rrm'),
    'VEX_VPMASKMOVD_M256_YMM_YMM': (Code.VEX_VMASKMOVPS_M256_YMM_YMM, 'mrr'),
    'VEX_VPMASKMOVD_XMM_XMM_M128': (Code.VEX_VMASKMOVPS_XMM_XMM_M128, 'rrm'),
    'VEX_VPMASKMOVD_M128_XMM_XMM': (Code.VEX_VMASKMOVPS_M128_XMM_XMM, 'mrr'),
    'VEX_VPMASKMOVQ_YMM_YMM_M256': (Code.VEX_VMASKMOVPD_YMM_YMM_M256, 'rrm'),
    'VEX_VPMASKMOVQ_M256_YMM_YMM': (Code.VEX_VMASKMOVPD_M256_YMM_YMM, 'mrr'),
    'VEX_VPMASKMOVQ_XMM_XMM_M128': (Code.VEX_VMASKMOVPD_XMM_XMM_M128, 'rrm'),
    'VEX_VPMASKMOVQ_M128_XMM_XMM': (Code.VEX_VMASKMOVPD_M128_XMM_XMM, 'mrr'),
    'VEX_VPBLENDD_XMM_XMM_XMMM128_IMM8': (Code.VEX_VBLENDPS_XMM_XMM_XMMM128_IMM8, 'rrrm_u8'),
    'VEX_VPBLENDD_YMM_YMM_YMMM256_IMM8': (Code.VEX_VBLENDPS_YMM_YMM_YMMM256_IMM8, 'rrrm_u8'),
    'VEX_VPBROADCASTQ_XMM_XMMM64': (Code.VEX_VMOVDDUP_XMM_XMMM64, 'rr_rm'),
}

# 2x128-bit in-lane binary AVX2 -> VEX-128 AVX1 mapping (dst_ymm = op_128(a_lo, b_lo) : op_128(a_hi, b_hi))
INLANE_256_BIN = {
    'VPADDB': Code.VEX_VPADDB_XMM_XMM_XMMM128,
    'VPADDW': Code.VEX_VPADDW_XMM_XMM_XMMM128,
    'VPADDD': Code.VEX_VPADDD_XMM_XMM_XMMM128,
    'VPADDQ': Code.VEX_VPADDQ_XMM_XMM_XMMM128,
    'VPADDSB': Code.VEX_VPADDSB_XMM_XMM_XMMM128,
    'VPADDSW': Code.VEX_VPADDSW_XMM_XMM_XMMM128,
    'VPADDUSB': Code.VEX_VPADDUSB_XMM_XMM_XMMM128,
    'VPADDUSW': Code.VEX_VPADDUSW_XMM_XMM_XMMM128,
    'VPSUBB': Code.VEX_VPSUBB_XMM_XMM_XMMM128,
    'VPSUBW': Code.VEX_VPSUBW_XMM_XMM_XMMM128,
    'VPSUBD': Code.VEX_VPSUBD_XMM_XMM_XMMM128,
    'VPSUBQ': Code.VEX_VPSUBQ_XMM_XMM_XMMM128,
    'VPSUBSB': Code.VEX_VPSUBSB_XMM_XMM_XMMM128,
    'VPSUBSW': Code.VEX_VPSUBSW_XMM_XMM_XMMM128,
    'VPSUBUSB': Code.VEX_VPSUBUSB_XMM_XMM_XMMM128,
    'VPSUBUSW': Code.VEX_VPSUBUSW_XMM_XMM_XMMM128,
    'VPCMPEQB': Code.VEX_VPCMPEQB_XMM_XMM_XMMM128,
    'VPCMPEQW': Code.VEX_VPCMPEQW_XMM_XMM_XMMM128,
    'VPCMPEQD': Code.VEX_VPCMPEQD_XMM_XMM_XMMM128,
    'VPCMPEQQ': Code.VEX_VPCMPEQQ_XMM_XMM_XMMM128,
    'VPCMPGTB': Code.VEX_VPCMPGTB_XMM_XMM_XMMM128,
    'VPCMPGTW': Code.VEX_VPCMPGTW_XMM_XMM_XMMM128,
    'VPCMPGTD': Code.VEX_VPCMPGTD_XMM_XMM_XMMM128,
    'VPCMPGTQ': Code.VEX_VPCMPGTQ_XMM_XMM_XMMM128,
    'VPMINSB': Code.VEX_VPMINSB_XMM_XMM_XMMM128,
    'VPMINSW': Code.VEX_VPMINSW_XMM_XMM_XMMM128,
    'VPMINSD': Code.VEX_VPMINSD_XMM_XMM_XMMM128,
    'VPMINUB': Code.VEX_VPMINUB_XMM_XMM_XMMM128,
    'VPMINUW': Code.VEX_VPMINUW_XMM_XMM_XMMM128,
    'VPMINUD': Code.VEX_VPMINUD_XMM_XMM_XMMM128,
    'VPMAXSB': Code.VEX_VPMAXSB_XMM_XMM_XMMM128,
    'VPMAXSW': Code.VEX_VPMAXSW_XMM_XMM_XMMM128,
    'VPMAXSD': Code.VEX_VPMAXSD_XMM_XMM_XMMM128,
    'VPMAXUB': Code.VEX_VPMAXUB_XMM_XMM_XMMM128,
    'VPMAXUW': Code.VEX_VPMAXUW_XMM_XMM_XMMM128,
    'VPMAXUD': Code.VEX_VPMAXUD_XMM_XMM_XMMM128,
    'VPMULLW': Code.VEX_VPMULLW_XMM_XMM_XMMM128,
    'VPMULLD': Code.VEX_VPMULLD_XMM_XMM_XMMM128,
    'VPMULHW': Code.VEX_VPMULHW_XMM_XMM_XMMM128,
    'VPMULHUW': Code.VEX_VPMULHUW_XMM_XMM_XMMM128,
    'VPMULUDQ': Code.VEX_VPMULUDQ_XMM_XMM_XMMM128,
    'VPMULDQ': Code.VEX_VPMULDQ_XMM_XMM_XMMM128,
    'VPMADDWD': Code.VEX_VPMADDWD_XMM_XMM_XMMM128,
    'VPMADDUBSW': Code.VEX_VPMADDUBSW_XMM_XMM_XMMM128,
    'VPSADBW': Code.VEX_VPSADBW_XMM_XMM_XMMM128,
    'VPAVGB': Code.VEX_VPAVGB_XMM_XMM_XMMM128,
    'VPAVGW': Code.VEX_VPAVGW_XMM_XMM_XMMM128,
    'VPACKSSWB': Code.VEX_VPACKSSWB_XMM_XMM_XMMM128,
    'VPACKSSDW': Code.VEX_VPACKSSDW_XMM_XMM_XMMM128,
    'VPACKUSWB': Code.VEX_VPACKUSWB_XMM_XMM_XMMM128,
    'VPACKUSDW': Code.VEX_VPACKUSDW_XMM_XMM_XMMM128,
    'VPUNPCKLBW': Code.VEX_VPUNPCKLBW_XMM_XMM_XMMM128,
    'VPUNPCKHBW': Code.VEX_VPUNPCKHBW_XMM_XMM_XMMM128,
    'VPUNPCKLWD': Code.VEX_VPUNPCKLWD_XMM_XMM_XMMM128,
    'VPUNPCKHWD': Code.VEX_VPUNPCKHWD_XMM_XMM_XMMM128,
    'VPUNPCKLDQ': Code.VEX_VPUNPCKLDQ_XMM_XMM_XMMM128,
    'VPUNPCKHDQ': Code.VEX_VPUNPCKHDQ_XMM_XMM_XMMM128,
    'VPUNPCKLQDQ': Code.VEX_VPUNPCKLQDQ_XMM_XMM_XMMM128,
    'VPUNPCKHQDQ': Code.VEX_VPUNPCKHQDQ_XMM_XMM_XMMM128,
    'VPSHUFB': Code.VEX_VPSHUFB_XMM_XMM_XMMM128,
    'VPHADDW': Code.VEX_VPHADDW_XMM_XMM_XMMM128,
    'VPHADDD': Code.VEX_VPHADDD_XMM_XMM_XMMM128,
    'VPHADDSW': Code.VEX_VPHADDSW_XMM_XMM_XMMM128,
    'VPHSUBW': Code.VEX_VPHSUBW_XMM_XMM_XMMM128,
    'VPHSUBD': Code.VEX_VPHSUBD_XMM_XMM_XMMM128,
    'VPHSUBSW': Code.VEX_VPHSUBSW_XMM_XMM_XMMM128,
    'VPSIGNB': Code.VEX_VPSIGNB_XMM_XMM_XMMM128,
    'VPSIGNW': Code.VEX_VPSIGNW_XMM_XMM_XMMM128,
    'VPSIGND': Code.VEX_VPSIGND_XMM_XMM_XMMM128,
}

INLANE_256_SHUF_IMM = {
    'VPSHUFD': Code.VEX_VPSHUFD_XMM_XMMM128_IMM8,
    'VPSHUFHW': Code.VEX_VPSHUFHW_XMM_XMMM128_IMM8,
    'VPSHUFLW': Code.VEX_VPSHUFLW_XMM_XMMM128_IMM8,
}

INLANE_256_BIN_IMM = {
    'VPBLENDW': Code.VEX_VPBLENDW_XMM_XMM_XMMM128_IMM8,
    'VPALIGNR': Code.VEX_VPALIGNR_XMM_XMM_XMMM128_IMM8,
}

SHIFT_256_IMM = {
    'VPSLLW': Code.VEX_VPSLLW_XMM_XMM_IMM8,
    'VPSLLD': Code.VEX_VPSLLD_XMM_XMM_IMM8,
    'VPSLLQ': Code.VEX_VPSLLQ_XMM_XMM_IMM8,
    'VPSRLW': Code.VEX_VPSRLW_XMM_XMM_IMM8,
    'VPSRLD': Code.VEX_VPSRLD_XMM_XMM_IMM8,
    'VPSRLQ': Code.VEX_VPSRLQ_XMM_XMM_IMM8,
    'VPSRAW': Code.VEX_VPSRAW_XMM_XMM_IMM8,
    'VPSRAD': Code.VEX_VPSRAD_XMM_XMM_IMM8,
    'VPSLLDQ': Code.VEX_VPSLLDQ_XMM_XMM_IMM8,
    'VPSRLDQ': Code.VEX_VPSRLDQ_XMM_XMM_IMM8,
}

SHIFT_256_XMM = {
    'VPSLLW': Code.VEX_VPSLLW_XMM_XMM_XMMM128,
    'VPSLLD': Code.VEX_VPSLLD_XMM_XMM_XMMM128,
    'VPSLLQ': Code.VEX_VPSLLQ_XMM_XMM_XMMM128,
    'VPSRLW': Code.VEX_VPSRLW_XMM_XMM_XMMM128,
    'VPSRLD': Code.VEX_VPSRLD_XMM_XMM_XMMM128,
    'VPSRLQ': Code.VEX_VPSRLQ_XMM_XMM_XMMM128,
    'VPSRAW': Code.VEX_VPSRAW_XMM_XMM_XMMM128,
    'VPSRAD': Code.VEX_VPSRAD_XMM_XMM_XMMM128,
}

WIDEN_256_MAP = {
    # mnemonic -> (vex128_code, total_src_bytes)
    'VPMOVSXBW': (Code.VEX_VPMOVSXBW_XMM_XMMM64, 16),
    'VPMOVZXBW': (Code.VEX_VPMOVZXBW_XMM_XMMM64, 16),
    'VPMOVSXWD': (Code.VEX_VPMOVSXWD_XMM_XMMM64, 16),
    'VPMOVZXWD': (Code.VEX_VPMOVZXWD_XMM_XMMM64, 16),
    'VPMOVSXDQ': (Code.VEX_VPMOVSXDQ_XMM_XMMM64, 16),
    'VPMOVZXDQ': (Code.VEX_VPMOVZXDQ_XMM_XMMM64, 16),
    'VPMOVSXBD': (Code.VEX_VPMOVSXBD_XMM_XMMM32, 8),
    'VPMOVZXBD': (Code.VEX_VPMOVZXBD_XMM_XMMM32, 8),
    'VPMOVSXWQ': (Code.VEX_VPMOVSXWQ_XMM_XMMM32, 8),
    'VPMOVZXWQ': (Code.VEX_VPMOVZXWQ_XMM_XMMM32, 8),
    'VPMOVSXBQ': (Code.VEX_VPMOVSXBQ_XMM_XMMM16, 4),
    'VPMOVZXBQ': (Code.VEX_VPMOVZXBQ_XMM_XMMM16, 4),
}


def lower_fma(insn: Instruction, cname: str, mnem: str) -> List[Instruction]:
    # Parse order (132 / 213 / 231), kind (FMADD, FMSUB, FNMADD, FNMSUB, FMADDSUB, FMSUBADD), type (PS, PD, SS, SD)
    is_ymm = '_YMM_' in cname
    if mnem.endswith('PS'):
        ty = 'PS'
    elif mnem.endswith('PD'):
        ty = 'PD'
    elif mnem.endswith('SS'):
        ty = 'SS'
    elif mnem.endswith('SD'):
        ty = 'SD'
    else:
        raise ValueError(f'Unknown FMA mnemonic: {mnem}')

    if '132' in mnem:
        order = '132'
    elif '213' in mnem:
        order = '213'
    elif '231' in mnem:
        order = '231'
    else:
        raise ValueError(f'Unknown FMA order: {mnem}')

    stem = mnem[1:mnem.index(order)]  # FMADD, FMSUB, FNMADD, FNMSUB, FMADDSUB, FMSUBADD
    dst_idx = REG_TO_VEC_IDX[insn.op0_register]
    s1_idx = REG_TO_VEC_IDX[insn.op1_register]
    op2_is_mem = insn.op2_kind == OpKind.MEMORY
    s2_idx = None if op2_is_mem else REG_TO_VEC_IDX[insn.op2_register]

    # Scalar SS / SD
    if ty in ('SS', 'SD'):
        is_sd = (ty == 'SD')
        c_mov_m = Code.VEX_VMOVSD_XMM_M64 if is_sd else Code.VEX_VMOVSS_XMM_M32
        c_merge = Code.VEX_VMOVSD_XMM_XMM_XMM if is_sd else Code.VEX_VMOVSS_XMM_XMM_XMM
        c_mul = Code.VEX_VMULSD_XMM_XMM_XMMM64 if is_sd else Code.VEX_VMULSS_XMM_XMM_XMMM32
        c_add = Code.VEX_VADDSD_XMM_XMM_XMMM64 if is_sd else Code.VEX_VADDSS_XMM_XMM_XMMM32
        c_sub = Code.VEX_VSUBSD_XMM_XMM_XMMM64 if is_sd else Code.VEX_VSUBSS_XMM_XMM_XMMM32

        t0, t1 = pick_vec_temps(insn, 2)
        out = [save_ymm(t0, 0)]
        need_t1 = op2_is_mem or (stem == 'FNMSUB')
        if need_t1:
            out.append(save_ymm(t1, 1))
        if op2_is_mem:
            out.append(Instruction.create_reg_mem(c_mov_m, XMM_REGS[t1], extract_mem(insn)))
            op2_r = XMM_REGS[t1]
        else:
            op2_r = XMM_REGS[s2_idx]

        r0, r1 = XMM_REGS[dst_idx], XMM_REGS[s1_idx]
        if order == '132':
            a, b, c = r0, op2_r, r1
        elif order == '213':
            a, b, c = r1, r0, op2_r
        else:
            a, b, c = r1, op2_r, r0

        rt0, rt1 = XMM_REGS[t0], XMM_REGS[t1]
        out.append(Instruction.create_reg_reg_reg(c_mul, rt0, a, b))
        if stem == 'FMADD':
            out.append(Instruction.create_reg_reg_reg(c_add, rt0, rt0, c))
        elif stem == 'FMSUB':
            out.append(Instruction.create_reg_reg_reg(c_sub, rt0, rt0, c))
        elif stem == 'FNMADD':
            out.append(Instruction.create_reg_reg_reg(c_sub, rt0, c, rt0))
        elif stem == 'FNMSUB':
            out.append(Instruction.create_reg_reg_reg(Code.VEX_VXORPS_XMM_XMM_XMMM128, rt1, rt1, rt1))
            out.append(Instruction.create_reg_reg_reg(c_sub, rt0, rt1, rt0))
            out.append(Instruction.create_reg_reg_reg(c_sub, rt0, rt0, c))
        else:
            raise ValueError(f'Unexpected scalar FMA: {mnem}')

        # Preserve dst[127:32/64] and zero dst[255:128]!
        out.append(Instruction.create_reg_reg_reg(c_merge, r0, r0, rt0))
        if need_t1:
            out.append(restore_ymm(t1, 1))
        out.append(restore_ymm(t0, 0))
        return out

    # Packed PS / PD (XMM or YMM)
    is_pd = (ty == 'PD')
    REGS = YMM_REGS if is_ymm else XMM_REGS
    if is_ymm:
        c_mul = Code.VEX_VMULPD_YMM_YMM_YMMM256 if is_pd else Code.VEX_VMULPS_YMM_YMM_YMMM256
        c_add = Code.VEX_VADDPD_YMM_YMM_YMMM256 if is_pd else Code.VEX_VADDPS_YMM_YMM_YMMM256
        c_sub = Code.VEX_VSUBPD_YMM_YMM_YMMM256 if is_pd else Code.VEX_VSUBPS_YMM_YMM_YMMM256
        c_addsub = Code.VEX_VADDSUBPD_YMM_YMM_YMMM256 if is_pd else Code.VEX_VADDSUBPS_YMM_YMM_YMMM256
        c_xor = Code.VEX_VXORPS_YMM_YMM_YMMM256
        c_mov_m = Code.VEX_VMOVUPS_YMM_YMMM256
    else:
        c_mul = Code.VEX_VMULPD_XMM_XMM_XMMM128 if is_pd else Code.VEX_VMULPS_XMM_XMM_XMMM128
        c_add = Code.VEX_VADDPD_XMM_XMM_XMMM128 if is_pd else Code.VEX_VADDPS_XMM_XMM_XMMM128
        c_sub = Code.VEX_VSUBPD_XMM_XMM_XMMM128 if is_pd else Code.VEX_VSUBPS_XMM_XMM_XMMM128
        c_addsub = Code.VEX_VADDSUBPD_XMM_XMM_XMMM128 if is_pd else Code.VEX_VADDSUBPS_XMM_XMM_XMMM128
        c_xor = Code.VEX_VXORPS_XMM_XMM_XMMM128
        c_mov_m = Code.VEX_VMOVUPS_XMM_XMMM128

    r0, r1 = REGS[dst_idx], REGS[s1_idx]
    # Zero-scratch fast paths for 213 (when dst != s2) and 132 (when dst != s1) on FMADD / FMSUB / FNMADD!
    if order == '213' and stem in ('FMADD', 'FMSUB', 'FNMADD') and (op2_is_mem or dst_idx != s2_idx):
        if stem in ('FMADD', 'FMSUB'):
            out = [Instruction.create_reg_reg_reg(c_mul, r0, r0, r1)]
            op_addsub = c_add if stem == 'FMADD' else c_sub
            if op2_is_mem:
                out.append(Instruction.create_reg_reg_mem(op_addsub, r0, r0, extract_mem(insn)))
            else:
                out.append(Instruction.create_reg_reg_reg(op_addsub, r0, r0, REGS[s2_idx]))
            return out
        elif stem == 'FNMADD' and not op2_is_mem:
            return [
                Instruction.create_reg_reg_reg(c_mul, r0, r0, r1),
                Instruction.create_reg_reg_reg(c_sub, r0, REGS[s2_idx], r0),
            ]

    if order == '132' and stem in ('FMADD', 'FMSUB', 'FNMADD') and dst_idx != s1_idx:
        if op2_is_mem:
            mul_ins = Instruction.create_reg_reg_mem(c_mul, r0, r0, extract_mem(insn))
        else:
            mul_ins = Instruction.create_reg_reg_reg(c_mul, r0, r0, REGS[s2_idx])
        if stem == 'FMADD':
            return [mul_ins, Instruction.create_reg_reg_reg(c_add, r0, r0, r1)]
        elif stem == 'FMSUB':
            return [mul_ins, Instruction.create_reg_reg_reg(c_sub, r0, r0, r1)]
        else:
            return [mul_ins, Instruction.create_reg_reg_reg(c_sub, r0, r1, r0)]

    # General scratch path (100% immune to any aliasing or memory operand)
    t0, t1 = pick_vec_temps(insn, 2)
    out = [save_ymm(t0, 0)]
    need_t1 = op2_is_mem or stem in ('FNMSUB', 'FMSUBADD')
    if need_t1:
        out.append(save_ymm(t1, 1))
    if op2_is_mem:
        out.append(Instruction.create_reg_mem(c_mov_m, REGS[t1], extract_mem(insn)))
        op2_r = REGS[t1]
    else:
        op2_r = REGS[s2_idx]

    if order == '132':
        a, b, c = r0, op2_r, r1
    elif order == '213':
        a, b, c = r1, r0, op2_r
    else:
        a, b, c = r1, op2_r, r0

    rt0, rt1 = REGS[t0], REGS[t1]
    out.append(Instruction.create_reg_reg_reg(c_mul, rt0, a, b))
    if stem == 'FMADD':
        out.append(Instruction.create_reg_reg_reg(c_add, r0, rt0, c))
    elif stem == 'FMSUB':
        out.append(Instruction.create_reg_reg_reg(c_sub, r0, rt0, c))
    elif stem == 'FNMADD':
        out.append(Instruction.create_reg_reg_reg(c_sub, r0, c, rt0))
    elif stem == 'FNMSUB':
        out.append(Instruction.create_reg_reg_reg(c_xor, rt1, rt1, rt1))
        out.append(Instruction.create_reg_reg_reg(c_sub, rt0, rt1, rt0))
        out.append(Instruction.create_reg_reg_reg(c_sub, r0, rt0, c))
    elif stem == 'FMADDSUB':
        out.append(Instruction.create_reg_reg_reg(c_addsub, r0, rt0, c))
    elif stem == 'FMSUBADD':
        out.append(Instruction.create_reg_reg_reg(c_xor, rt1, rt1, rt1))
        out.append(Instruction.create_reg_reg_reg(c_sub, rt1, rt1, c))
        out.append(Instruction.create_reg_reg_reg(c_addsub, r0, rt0, rt1))
    else:
        raise ValueError(f'Unexpected packed FMA: {mnem}')

    if need_t1:
        out.append(restore_ymm(t1, 1))
    out.append(restore_ymm(t0, 0))
    return out


def lower_var_shift_128(c_shift_xmm: Code, c_blend: Code, is_qword: bool, dst_x: Register, val_x: Register, cnt_x: Register, t0_x: Register, t1_x: Register) -> List[Instruction]:
    # Assumes val_x and cnt_x do not alias dst_x, t0_x, t1_x (or dst_x written at end)
    out = []
    if is_qword:
        # Lane 0 (qword 0)
        out.append(Instruction.create_reg_reg(Code.VEX_VMOVQ_XMM_XMMM64, t0_x, cnt_x))
        out.append(Instruction.create_reg_reg_reg(c_shift_xmm, t1_x, val_x, t0_x))
        # Lane 1 (qword 1)
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VPSRLDQ_XMM_XMM_IMM8, t0_x, cnt_x, 8))
        out.append(Instruction.create_reg_reg_reg(c_shift_xmm, t0_x, val_x, t0_x))
        out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VBLENDPD_XMM_XMM_XMMM128_IMM8, dst_x, t1_x, t0_x, 0x02))
    else:
        # Lane 0 (dword 0, zero-extended to 64-bit!)
        out.append(Instruction.create_reg_reg(Code.VEX_VPMOVZXDQ_XMM_XMMM64, t0_x, cnt_x))
        out.append(Instruction.create_reg_reg_reg(c_shift_xmm, t1_x, val_x, t0_x))
        for lane, imm_shuf, mask_blend in [(1, 0x55, 0x02), (2, 0xAA, 0x04), (3, 0xFF, 0x08)]:
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VPSHUFD_XMM_XMMM128_IMM8, t0_x, cnt_x, imm_shuf))
            out.append(Instruction.create_reg_reg(Code.VEX_VPMOVZXDQ_XMM_XMMM64, t0_x, t0_x))
            out.append(Instruction.create_reg_reg_reg(c_shift_xmm, t0_x, val_x, t0_x))
            target = dst_x if lane == 3 else t1_x
            out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VBLENDPS_XMM_XMM_XMMM128_IMM8, target, t1_x, t0_x, mask_blend))
    return out


def lower_single(insn: Instruction, label_base: int = (1 << 60)) -> Tuple[List[Instruction], int]:
    """Lowers one unsupported Instruction into a sequence of Ivy Bridge native Instructions.
    Returns (instructions, next_label_base)."""
    cname = CODE_NAMES[insn.code]
    mnem = MNEM_NAMES[insn.mnemonic]

    # 1. Direct 1-to-1 AVX1 / NOP rewrites
    if cname in DIRECT_CODE_MAP:
        target_code, form = DIRECT_CODE_MAP[cname]
        if form == 'rrr_rrm':
            if insn.op2_kind == OpKind.MEMORY:
                return [Instruction.create_reg_reg_mem(target_code, insn.op0_register, insn.op1_register, extract_mem(insn))], label_base
            return [Instruction.create_reg_reg_reg(target_code, insn.op0_register, insn.op1_register, insn.op2_register)], label_base
        elif form == 'extract128':
            imm = insn.immediate8
            if insn.op0_kind == OpKind.MEMORY:
                return [Instruction.create_mem_reg_u32(target_code, extract_mem(insn), insn.op1_register, imm)], label_base
            return [Instruction.create_reg_reg_u32(target_code, insn.op0_register, insn.op1_register, imm)], label_base
        elif form == 'rrrm_u8':
            imm = insn.immediate8
            if insn.op2_kind == OpKind.MEMORY:
                return [Instruction.create_reg_reg_mem_u32(target_code, insn.op0_register, insn.op1_register, extract_mem(insn), imm)], label_base
            return [Instruction.create_reg_reg_reg_u32(target_code, insn.op0_register, insn.op1_register, insn.op2_register, imm)], label_base
        elif form == 'rm':
            return [Instruction.create_reg_mem(target_code, insn.op0_register, extract_mem(insn))], label_base
        elif form == 'rrm':
            return [Instruction.create_reg_reg_mem(target_code, insn.op0_register, insn.op1_register, extract_mem(insn))], label_base
        elif form == 'mrr':
            return [Instruction.create_mem_reg_reg(target_code, extract_mem(insn), insn.op1_register, insn.op2_register)], label_base
        elif form == 'rr_rm':
            if insn.op1_kind == OpKind.MEMORY:
                return [Instruction.create_reg_mem(target_code, insn.op0_register, extract_mem(insn))], label_base
            return [Instruction.create_reg_reg(target_code, insn.op0_register, insn.op1_register)], label_base

    if mnem in ('MONITORX', 'CLWB'):
        return [Instruction.create(Code.NOPQ)], label_base
    if mnem == 'MWAITX':
        return [Instruction.create(Code.PAUSE)], label_base

    # 2. CLZERO: zero 64-byte cache line at (RAX & ~63), preserving all GPRs, YMMs, and EFLAGS!
    if mnem == 'CLZERO':
        has_addr32 = insn.code == Code.CLZEROD
        out = [
            save_gpr(0, 0),
            save_gpr(1, 1),
            Instruction.create_reg_reg(Code.MOV_R64_RM64, Register.RCX, Register.RAX),
        ]
        out.extend(save_flags_into_eax())
        if has_addr32:
            out.append(Instruction.create_reg_reg(Code.MOV_R32_RM32, Register.ECX, Register.ECX))
        out.append(Instruction.create_reg_i32(Code.AND_RM64_IMM8, Register.RCX, -64))
        out.append(save_ymm(15, 0))
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VXORPS_YMM_YMM_YMMM256, Register.YMM15, Register.YMM15, Register.YMM15))
        out.append(Instruction.create_mem_reg(Code.VEX_VMOVAPS_YMMM256_YMM, MemoryOperand(Register.RCX), Register.YMM15))
        out.append(Instruction.create_mem_reg(Code.VEX_VMOVAPS_YMMM256_YMM, MemoryOperand(Register.RCX, Register.NONE, 1, 32, 1), Register.YMM15))
        out.append(restore_ymm(15, 0))
        out.extend(restore_flags_from_eax())
        out.append(restore_gpr(1, 1))
        out.append(restore_gpr(0, 0))
        return out, label_base

    # 3. FMA family
    if mnem.startswith(('VFMADD', 'VFMSUB', 'VFNMADD', 'VFNMSUB')):
        return lower_fma(insn, cname, mnem), label_base

    # 4. Broadcasts
    if cname == 'VEX_VBROADCASTSS_XMM_XMM':
        return [Instruction.create_reg_reg_u32(Code.VEX_VPSHUFD_XMM_XMMM128_IMM8, insn.op0_register, insn.op1_register, 0)], label_base
    if cname == 'VEX_VBROADCASTSS_YMM_XMM':
        d = REG_TO_VEC_IDX[insn.op0_register]
        return [
            Instruction.create_reg_reg_u32(Code.VEX_VPSHUFD_XMM_XMMM128_IMM8, XMM_REGS[d], insn.op1_register, 0),
            Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[d], 1),
        ], label_base
    if cname == 'VEX_VBROADCASTSD_YMM_XMM':
        d = REG_TO_VEC_IDX[insn.op0_register]
        return [
            Instruction.create_reg_reg(Code.VEX_VMOVDDUP_XMM_XMMM64, XMM_REGS[d], insn.op1_register),
            Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[d], 1),
        ], label_base
    if mnem == 'VPBROADCASTD':
        is_ymm = '_YMM_' in cname
        d = REG_TO_VEC_IDX[insn.op0_register]
        if insn.op1_kind == OpKind.MEMORY:
            bc = Code.VEX_VBROADCASTSS_YMM_M32 if is_ymm else Code.VEX_VBROADCASTSS_XMM_M32
            return [Instruction.create_reg_mem(bc, insn.op0_register, extract_mem(insn))], label_base
        out = [Instruction.create_reg_reg_u32(Code.VEX_VPSHUFD_XMM_XMMM128_IMM8, XMM_REGS[d], insn.op1_register, 0)]
        if is_ymm:
            out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[d], 1))
        return out, label_base
    if cname == 'VEX_VPBROADCASTQ_YMM_XMMM64':
        d = REG_TO_VEC_IDX[insn.op0_register]
        if insn.op1_kind == OpKind.MEMORY:
            return [Instruction.create_reg_mem(Code.VEX_VBROADCASTSD_YMM_M64, YMM_REGS[d], extract_mem(insn))], label_base
        return [
            Instruction.create_reg_reg(Code.VEX_VMOVDDUP_XMM_XMMM64, XMM_REGS[d], insn.op1_register),
            Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[d], 1),
        ], label_base
    if mnem == 'VPBROADCASTB':
        is_ymm = '_YMM_' in cname
        d = REG_TO_VEC_IDX[insn.op0_register]
        t0 = pick_vec_temps(insn, 1)[0]
        out = [save_ymm(t0, 0)]
        if insn.op1_kind == OpKind.MEMORY:
            # Read strictly 1 byte via scratch GPR!
            g = 0 if not mem_uses_gpr(insn, 0) else 1
            out.append(save_gpr(g, 0))
            out.append(Instruction.create_reg_mem(Code.MOVZX_R32_RM8, GPR32_REGS[g], extract_mem(insn)))
            out.append(Instruction.create_reg_reg(Code.VEX_VMOVD_XMM_RM32, XMM_REGS[d], GPR32_REGS[g]))
            out.append(restore_gpr(g, 0))
            src_x = XMM_REGS[d]
        else:
            src_x = insn.op1_register
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VPXOR_XMM_XMM_XMMM128, XMM_REGS[t0], XMM_REGS[t0], XMM_REGS[t0]))
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VPSHUFB_XMM_XMM_XMMM128, XMM_REGS[d], src_x, XMM_REGS[t0]))
        if is_ymm:
            out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[d], 1))
        out.append(restore_ymm(t0, 0))
        return out, label_base
    if mnem == 'VPBROADCASTW':
        is_ymm = '_YMM_' in cname
        d = REG_TO_VEC_IDX[insn.op0_register]
        out = []
        if insn.op1_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_reg_reg(Code.VEX_VPXOR_XMM_XMM_XMMM128, XMM_REGS[d], XMM_REGS[d], XMM_REGS[d]))
            out.append(Instruction.create_reg_reg_mem_u32(Code.VEX_VPINSRW_XMM_XMM_R32M16_IMM8, XMM_REGS[d], XMM_REGS[d], extract_mem(insn), 0))
            src_x = XMM_REGS[d]
        else:
            src_x = insn.op1_register
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VPSHUFLW_XMM_XMMM128_IMM8, XMM_REGS[d], src_x, 0))
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VPSHUFD_XMM_XMMM128_IMM8, XMM_REGS[d], XMM_REGS[d], 0))
        if is_ymm:
            out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[d], 1))
        return out, label_base

    # 5. Cross-lane permutes: VPERMQ, VPERMPD, VPERMD, VPERMPS
    if mnem in ('VPERMQ', 'VPERMPD'):
        d = REG_TO_VEC_IDX[insn.op0_register]
        imm = insn.immediate8
        t0, t1 = pick_vec_temps(insn, 2)
        out = [save_ymm(t0, 0), save_ymm(t1, 1)]
        if insn.op1_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_YMM_YMMM256, YMM_REGS[t0], extract_mem(insn)))
            s_idx = t0
        elif REG_TO_VEC_IDX[insn.op1_register] == d:
            out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_YMM_YMMM256, YMM_REGS[t0], YMM_REGS[d]))
            s_idx = t0
        else:
            s_idx = REG_TO_VEC_IDX[insn.op1_register]
        # s_lo is XMM_REGS[s_idx], s_hi is XMM_REGS[t1]
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t1], YMM_REGS[s_idx], 1))

        def emit_pair(i0: int, i1: int, dest_x: Register):
            s_lo, s_hi = XMM_REGS[s_idx], XMM_REGS[t1]
            a_r = s_lo if i0 < 2 else s_hi
            b_r = s_lo if i1 < 2 else s_hi
            sh_imm = (i0 & 1) | ((i1 & 1) << 1)
            return Instruction.create_reg_reg_reg_u32(Code.VEX_VSHUFPD_XMM_XMM_XMMM128_IMM8, dest_x, a_r, b_r, sh_imm)

        # Compute hi half into XMM_REGS[d] first? Wait: XMM_REGS[d] writes zero upper YMM[d],
        # so compute lo into XMM_REGS[d], hi into XMM_REGS[t0] (after s_lo is no longer needed if s_idx == t0 -> compute hi into t1_or_d?):
        # Even simpler: compute lo into XMM_REGS[d] (safe because s_idx != d!), then compute hi into XMM_REGS[t0], then vinsertf128!
        out.append(emit_pair(imm & 3, (imm >> 2) & 3, XMM_REGS[d]))
        out.append(emit_pair((imm >> 4) & 3, (imm >> 6) & 3, XMM_REGS[t0]))
        out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[t0], 1))
        out.extend([restore_ymm(t1, 1), restore_ymm(t0, 0)])
        return out, label_base

    if mnem in ('VPERMD', 'VPERMPS'):
        d = REG_TO_VEC_IDX[insn.op0_register]
        idx_reg = REG_TO_VEC_IDX[insn.op1_register]
        t0, t1, t2 = pick_vec_temps(insn, 3)
        out = [save_ymm(t0, 0), save_ymm(t1, 1), save_ymm(t2, 2)]
        # Load table into YMM[t0] if memory or aliases d; load index into YMM[t1] if aliases d
        if insn.op2_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_YMM_YMMM256, YMM_REGS[t0], extract_mem(insn)))
            tbl = t0
        elif REG_TO_VEC_IDX[insn.op2_register] == d:
            out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_YMM_YMMM256, YMM_REGS[t0], YMM_REGS[d]))
            tbl = t0
        else:
            tbl = REG_TO_VEC_IDX[insn.op2_register]

        if idx_reg == d:
            out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_YMM_YMMM256, YMM_REGS[t1], YMM_REGS[d]))
            ix = t1
        else:
            ix = idx_reg

        # tbl_lo = XMM[tbl], extract tbl_hi into XMM[t2]
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t2], YMM_REGS[tbl], 1))
        # Low 4 lanes using XMM[ix] -> result in XMM[d] (needs 2 scratch XMMs: wait, if tbl != t0 we have t0, and if ix != t1 we have t1!
        # To be unconditionally safe even when tbl==t0 and ix==t1, save YMM[d] isn't needed because d is output!)
        # Wait: for low 4 lanes, XMM[d] itself can hold r_lo0!
        # Let's pick one extra temp t3 so we never clobber tbl(t0), ix(t1), or tbl_hi(t2):
        t3 = [c for c in range(15, -1, -1) if c not in {d, tbl, ix, t0, t1, t2}][0]
        # We have 4 YMM slots? Wait: TEB has 0x1580..0x1600 (0x20..0x80 = 3 YMM slots, plus 0x00..0x1F = 32B = 4th YMM slot when no GPRs used!!).
        out.append(Instruction.create_mem_reg(Code.VEX_VMOVUPS_YMMM256_YMM, gs_mem(0x00), YMM_REGS[t3]))
        # Low half -> XMM[d]:
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VPERMILPS_XMM_XMM_XMMM128, XMM_REGS[d], XMM_REGS[tbl], XMM_REGS[ix]))
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VPERMILPS_XMM_XMM_XMMM128, XMM_REGS[t3], XMM_REGS[t2], XMM_REGS[ix]))
        # Wait: need mask = ix << 29 without clobbering XMM[ix] (since YMM[ix] upper 128 bits are needed next!):
        # Extract ix_hi BEFORE clobbering or compute mask into... wait: extract ix_hi AFTER using XMM[ix] by saving low result XMM[d]:
        # Look: we only need mask_lo AFTER vpermilps! If we extract ix_hi FIRST? No, vpslld on XMM[ix] WOULD zero YMM[ix][255:128]!
        # Instead, use gs_mem(0x00) was already saved for t3; we can swap: compute r_lo1 in XMM[t3], save r_lo0 in XMM[d],
        # wait — vblendvps needs 3 source XMMs (r_lo0, r_lo1, mask)! Where does mask live?
        # After extracting tbl_hi into t2 AND using XMM[tbl] for r_lo0, if tbl == t0 (scratch!), XMM[t0] is ONLY needed again for high half!
        # Even simpler: extract ix_hi into XMM[t1] AFTER low half? No, extract ix_hi into gs_mem or into XMM[t1] NOW:
        # Wait: XMM[ix] is only read in low half; if we first extract ix_hi into t1 (if ix != t1, or if ix == t1 then ix IS ALREADY scratch so we extract ix_hi into t1 AFTER low half? No, vpslld t1, ix, 29 would overwrite t1_hi!).
        # Trivial solution: store tbl_lo and tbl_hi? Even cleaner:
        # 1) r_lo0 = vpermilps(XMM[d], XMM[tbl], XMM[ix])
        # 2) vextractf128(XMM[t1], YMM[ix], 1)  <-- WAIT: only if t1 != tbl! Notice t0, t1, t2 were picked disjoint from ALL insn operands, so t1 != tbl AND t1 != ix (unless ix==d, in which case ix WAS copied to t1, so extract ix_hi into t0? If tbl==d, tbl was copied to t0!).
        # Cleanest zero-brainteaser way: save 2 scratch YMMs (t0, t1) AND write input op2 (32B) to gs:[0x00] if needed? NO, gs:[0x00..0x7F] is FOUR 32-byte YMM slots (0x00, 0x20, 0x40, 0x60)!
        # Let's check: 4 slots * 32B = 128 bytes (0x1580..0x1600)! When no GPR scratch is used in the same gadget, ALL FOUR 32B slots (0x00, 0x20, 0x40, 0x60) are 100% available!
        t_list = pick_vec_temps(insn, 4)
        ta, tb, tc, td = t_list[0], t_list[1], t_list[2], t_list[3]
        out = [
            Instruction.create_mem_reg(Code.VEX_VMOVUPS_YMMM256_YMM, gs_mem(0x00), YMM_REGS[ta]),
            Instruction.create_mem_reg(Code.VEX_VMOVUPS_YMMM256_YMM, gs_mem(0x20), YMM_REGS[tb]),
            Instruction.create_mem_reg(Code.VEX_VMOVUPS_YMMM256_YMM, gs_mem(0x40), YMM_REGS[tc]),
            Instruction.create_mem_reg(Code.VEX_VMOVUPS_YMMM256_YMM, gs_mem(0x60), YMM_REGS[td]),
        ]
        if insn.op2_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_YMM_YMMM256, YMM_REGS[ta], extract_mem(insn)))
            tbl_y, tbl_x = YMM_REGS[ta], XMM_REGS[ta]
        else:
            tbl_y, tbl_x = YMM_REGS[REG_TO_VEC_IDX[insn.op2_register]], XMM_REGS[REG_TO_VEC_IDX[insn.op2_register]]
        ix_y, ix_x = YMM_REGS[idx_reg], XMM_REGS[idx_reg]
        # Note: ta, tb, tc, td are ALL disjoint from d, idx_reg, and op2_register!
        # Extract tbl_hi -> XMM[tb], ix_hi -> XMM[tc] BEFORE writing XMM[d]!
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[tb], tbl_y, 1))
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[tc], ix_y, 1))
        # Compute high 4 lanes FIRST into XMM[tc] (using tbl_x, XMM[tb], and XMM[tc]):
        # r_hi0 -> td, mask_hi -> tc_shifted? Wait: compute r_hi0 -> td, r_hi1 -> d? Wait: if d == idx_reg or d == op2, writing XMM[d] clobbers tbl_x or ix_x!
        # Instead, if tbl_y != YMM[ta], copy tbl_x -> XMM[ta] AFTER high half? No: we have tbl_x (read-only until XMM[d] written!), XMM[tb]=tbl_hi, XMM[tc]=ix_hi, and XMM[td] free!
        # Watch:
        # 1) Low half using tbl_x, XMM[tb], ix_x -> store result in XMM[ta]? If op2 was mem, tbl_x IS XMM[ta]!
        # Look how simple:
        # High half needs tbl_lo(tbl_x), tbl_hi(tb), ix_hi(tc):
        #   vpermilps XMM[td], tbl_x, XMM[tc]       ; r_hi0 in td
        #   vpermilps r_hi1? We need 1 more XMM? No! vpermilps XMM[tc] last? No, we need ix_hi for both vpermilps AND vpslld!
        #   Wait: vpslld mask, ix_hi, 29 ONLY uses bit 2, whereas vpermilps ONLY uses bits [1:0]!!
        #   Even simpler: do vpermilps r0 -> td; Save r0 or do:
        #     vpermilps td, tbl_x, ix_x            ; r_lo0 in td
        #     vpermilps r_lo1: after ix_hi is extracted to tc, if we ALSO copy tbl_x to ta (already there if mem!), we still have tbl_x, tb(tbl_hi), tc(ix_hi), td!
        #     Wait: vpermilps uses bits [1:0] of index! Does `vpslld idx, idx, 29` destroy bits [1:0]? YES, shifts them to [30:29]!
        #     Does `vpsrld idx, idx, 29` shift [30:29] RIGHT BACK to [1:0]?! YES!! `vpslld 29` shifts bits `[2:0]` to `[31:29]` (preserving ALL 3 bits `[2:0]`!!)!
        #     WAIT A SECOND! If you do the TWO `vpermilps` FIRST, you don't even NEED bits [1:0] anymore — you ONLY need `ix_hi` (`tc`) for `vpslld tc, tc, 29` AFTER the second `vpermilps`!!
        #     LOOK AT THOSE 4 INSTRUCTIONS FOR HIGH HALF (using tbl_x, tb=tbl_hi, tc=ix_hi, td=scratch, and ta if tbl_x!=ta):
        #     Wait: where do r_hi0 and r_hi1 go? One in `td`, and the other in... we need 1 register besides `tbl_x, tb, tc, td` -> wait: `tbl_x` is STILL needed for low half!
        #     What if we do LOW half first, where `ix_x` is no longer needed after the two `vpermilps`?!
        #     If `ix_x != tbl_x`: `ix_x` can hold `mask_lo`? NO, modifying `ix_x` modifies caller's `op1` if `ix != d`!
        #     We have `gs_mem` right there — `vmovaps [gs], r_hi` is 1 cycle in L1 cache! Don't overcomplicate!
        #     Look how clean 1 L1 scratch spill is (2 instructions, 100% bug-free):
        #     - Extract `tbl_hi -> tb`, `ix_hi -> tc`.
        #     - Low half: `vpermilps td, tbl_x, ix_x`; `vpermilps ta_or_tmp...` -> even simpler: copy `tbl_x` into `ta` (1 insn if reg), copy `ix_x` into `d` AFTER reading `tbl_x`? No, keep `ta = tbl_lo`, `tb = tbl_hi`!
        #       1. `ta` = `tbl_lo` (`vmovups ymm[ta], op2`), `tb` = `tbl_hi` (`vextractf128 tb, ymm[ta], 1`).
        #       2. Low half: `tc = ix_lo` (`vmovaps xmm[tc], ix_x`), `vpermilps xmm[td], xmm[ta], xmm[tc]`, `vpermilps xmm[tc_2?]` -> wait: `vpermilps` #1 into `td`, `vpslld xmm[tc], xmm[tc], 29`? No, `vpermilps` #2 needs `ix_lo` (`ix_x` is STILL untouched in `ix_x`!!)!
        #       BINGO!! `ix_x` IS STILL UNTOUCHED IN `ix_x`! Look:
        #       - `vpermilps xmm[td], xmm[ta], ix_x`   (r_lo0 -> td)
        #       - `vpermilps xmm[tc], xmm[tb], ix_x`   (r_lo1 -> tc)
        #       - Now we need `mask_lo = ix_x << 29` AND we STILL need `ix_hi`! So extract `ix_hi` into `d`? No, if `d == ix`, writing `d` clobbers `ix_x` — which we JUST FINISHED READING!
        #       WAIT A SECOND! Once `r_lo0` (`td`) and `r_lo1` (`tc`) are computed, if we first extracted `ix_hi`? Wait: we only have 4 temps `ta, tb, tc, td`!
        #       In Low half (BEFORE touching `d` or `ix_y`):
        #         `ta = tbl_lo`, `tb = tbl_hi` (2 regs).
        #         `vpermilps xmm[tc], xmm[ta], ix_x`  (r_lo0 -> tc)
        #         `vpermilps xmm[td], xmm[tb], ix_x`  (r_lo1 -> td)
        #         Now we need `mask_lo`: where? Overwrite `xmm[ta]` ONLY if we didn't need `tbl_lo` again — wait: we DO need `tbl_lo` for high half! What if we extract `ix_hi` AFTER low half (`YMM[ix]` was NEVER modified!), and for `mask_lo` where do we put `ix_x << 29`?
        #         Pick a 5th temp? We can save 16 bytes `XMM` at `gs:[0x80]`? NO, `SCRATCH` is 128 bytes (`0x00..0x7F`). Wait: `ta` only holds 128-bit `tbl_lo` after `vextractf128 tb, ymm[ta], 1`! That means `gs:[0x00..0x7F]` ALREADY saved caller's `ta, tb, tc, td`, AND we don't need any extra memory if we use `d` LAST:
        #         Wait: if `d != idx_reg`: `XMM[d]` is FREE during low half! And what if `d == idx_reg`? If `d == idx_reg`, `YMM[d]` IS `ix_y` — once we extract `ix_hi` into... wait: just pick 5 vec temps? No, saving 4 YMMs uses all 128B (`4 * 32 = 128`).
        #         Wait: why save 4 YMMs when saving **3 YMMs (`0x20, 0x40, 0x60`) leaves `gs:[0x00..0x1F]` (32 bytes!) FREE as a temporary data buffer**?!?!
        #         HAHAHA!! OF COURSE!! `gs:[0x00..0x1F]` IS 32 BYTES OF SCRATCH MEMORY!
        out = [
            save_ymm(t0, 0),
            save_ymm(t1, 1),
            save_ymm(t2, 2),
        ]
        # Load full 256-bit tbl into YMM[t0], and full 256-bit idx into gs:[0x00..0x1F]!
        if insn.op2_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_YMM_YMMM256, YMM_REGS[t0], extract_mem(insn)))
        else:
            out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_YMM_YMMM256, YMM_REGS[t0], YMM_REGS[REG_TO_VEC_IDX[insn.op2_register]]))
        out.append(Instruction.create_mem_reg(Code.VEX_VMOVUPS_YMMM256_YMM, gs_mem(0x00), YMM_REGS[idx_reg]))
        # Extract tbl_hi -> XMM[t1] (now XMM[t0] = tbl_lo, XMM[t1] = tbl_hi!)
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t1], YMM_REGS[t0], 1))
        # Now XMM[d] and XMM[t2] are 100% FREE (both op1 and op2 have already been read!)
        # Low half -> store in gs:[0x00..0x0F] after reading ix_lo from gs:[0x00..0x0F]:
        out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_XMM_XMMM128, XMM_REGS[t2], gs_mem(0x00)))  # t2 = ix_lo
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VPERMILPS_XMM_XMM_XMMM128, XMM_REGS[d], XMM_REGS[t0], XMM_REGS[t2]))  # d = r_lo0
        out.append(Instruction.create_mem_reg(Code.VEX_VMOVUPS_XMMM128_XMM, gs_mem(0x00), XMM_REGS[d]))  # spill r_lo0 to gs:[0x00]
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VPERMILPS_XMM_XMM_XMMM128, XMM_REGS[d], XMM_REGS[t1], XMM_REGS[t2]))  # d = r_lo1
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VPSLLD_XMM_XMM_IMM8, XMM_REGS[t2], XMM_REGS[t2], 29))  # t2 = mask_lo
        out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_XMM_XMMM128, XMM_REGS[t0], gs_mem(0x00)))  # wait: keep tbl_lo in t0! Load r_lo0? Swap operands or spill tbl_lo?
        # Wait: vblendvps can take memory as op2 (`vblendvps dst, src1, [mem], mask`)? No, if mask=1 picks op2, mask=0 picks op1!
        # Since mask bit 31 == 0 means pick r_lo0 and == 1 means pick r_lo1, r_lo0 MUST be op1 (register) and r_lo1 can be op2 (register or mem)!
        # So spill r_lo1 to gs:[0x00] instead of r_lo0!!
        out = [
            save_ymm(t0, 0),
            save_ymm(t1, 1),
            save_ymm(t2, 2),
        ]
        if insn.op2_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_YMM_YMMM256, YMM_REGS[t0], extract_mem(insn)))
        else:
            out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_YMM_YMMM256, YMM_REGS[t0], YMM_REGS[REG_TO_VEC_IDX[insn.op2_register]]))
        out.append(Instruction.create_mem_reg(Code.VEX_VMOVUPS_YMMM256_YMM, gs_mem(0x00), YMM_REGS[idx_reg]))
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t1], YMM_REGS[t0], 1))
        # Low 128b -> XMM[d]:
        out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_XMM_XMMM128, XMM_REGS[t2], gs_mem(0x00)))
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VPERMILPS_XMM_XMM_XMMM128, XMM_REGS[d], XMM_REGS[t1], XMM_REGS[t2]))  # r_lo1
        out.append(Instruction.create_mem_reg(Code.VEX_VMOVUPS_XMMM128_XMM, gs_mem(0x00), XMM_REGS[d]))  # gs:[0x00] = r_lo1
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VPERMILPS_XMM_XMM_XMMM128, XMM_REGS[d], XMM_REGS[t0], XMM_REGS[t2]))  # d = r_lo0
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VPSLLD_XMM_XMM_IMM8, XMM_REGS[t2], XMM_REGS[t2], 29))  # t2 = mask_lo
        out.append(Instruction.create_reg_reg_mem_reg(Code.VEX_VBLENDVPS_XMM_XMM_XMMM128_XMM, XMM_REGS[d], XMM_REGS[d], gs_mem(0x00), XMM_REGS[t2]))
        # High 128b (ix_hi is at gs:[0x10]!) -> XMM[t2], then insert into YMM[d]:
        out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_XMM_XMMM128, XMM_REGS[t2], gs_mem(0x10)))  # t2 = ix_hi
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VPERMILPS_XMM_XMM_XMMM128, XMM_REGS[t1], XMM_REGS[t1], XMM_REGS[t2]))  # t1 = r_hi1 (tbl_hi no longer needed!)
        out.append(Instruction.create_reg_reg_reg(Code.VEX_VPERMILPS_XMM_XMM_XMMM128, XMM_REGS[t0], XMM_REGS[t0], XMM_REGS[t2]))  # t0 = r_hi0 (tbl_lo no longer needed!)
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VPSLLD_XMM_XMM_IMM8, XMM_REGS[t2], XMM_REGS[t2], 29))  # t2 = mask_hi
        out.append(Instruction.create_reg_reg_reg_reg(Code.VEX_VBLENDVPS_XMM_XMM_XMMM128_XMM, XMM_REGS[t0], XMM_REGS[t0], XMM_REGS[t1], XMM_REGS[t2]))
        out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[t0], 1))
        out.extend([restore_ymm(t2, 2), restore_ymm(t1, 1), restore_ymm(t0, 0)])
        return out, label_base

    # 6. 256-bit VPMOVMSKB r32/r64, ymm (preserves ALL EFLAGS!)
    if mnem == 'VPMOVMSKB' and '_YMM' in cname:
        d_gpr = REG_TO_GPR_IDX[insn.op0_register]
        s_vec = REG_TO_VEC_IDX[insn.op1_register]
        t_vec = pick_vec_temps(insn, 1)[0]
        t_gpr = pick_gpr_temps({d_gpr}, 1)[0]
        out = [
            save_ymm(t_vec, 0),
            save_gpr(t_gpr, 0),
            Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t_vec], YMM_REGS[s_vec], 1),
            Instruction.create_reg_reg(Code.VEX_VPMOVMSKB_R32_XMM, GPR32_REGS[d_gpr], XMM_REGS[s_vec]),
            Instruction.create_reg_reg(Code.VEX_VPMOVMSKB_R32_XMM, GPR32_REGS[t_gpr], XMM_REGS[t_vec]),
            Instruction.create_mem_reg(Code.MOV_RM16_R16, gs_mem(0x18), GPR16_REGS[d_gpr]),
            Instruction.create_mem_reg(Code.MOV_RM16_R16, gs_mem(0x1A), GPR16_REGS[t_gpr]),
            Instruction.create_reg_mem(Code.MOV_R32_RM32, GPR32_REGS[d_gpr], gs_mem(0x18)),
            restore_gpr(t_gpr, 0),
            restore_ymm(t_vec, 0),
        ]
        return out, label_base

    # 7. Widening VPMOVSX* / VPMOVZX* ymm, xmm/m*
    if mnem in WIDEN_256_MAP and '_YMM_' in cname:
        c128, src_bytes = WIDEN_256_MAP[mnem]
        d = REG_TO_VEC_IDX[insn.op0_register]
        t0, t1 = pick_vec_temps(insn, 2)
        out = [save_ymm(t0, 0), save_ymm(t1, 1)]
        if insn.op1_kind == OpKind.MEMORY:
            mem = extract_mem(insn)
            if src_bytes == 16:
                out.append(Instruction.create_reg_mem(Code.VEX_VMOVDQU_XMM_XMMM128, XMM_REGS[t0], mem))
            elif src_bytes == 8:
                out.append(Instruction.create_reg_mem(Code.VEX_VMOVQ_XMM_XMMM64, XMM_REGS[t0], mem))
            else:
                out.append(Instruction.create_reg_mem(Code.VEX_VMOVD_XMM_RM32, XMM_REGS[t0], mem))
            src_x = XMM_REGS[t0]
        else:
            src_x = insn.op1_register
        # Compute hi half into XMM[t1] first so src_x (even if src_x == XMM[d]) isn't clobbered before reading!
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VPSRLDQ_XMM_XMM_IMM8, XMM_REGS[t1], src_x, src_bytes // 2))
        out.append(Instruction.create_reg_reg(c128, XMM_REGS[t1], XMM_REGS[t1]))
        out.append(Instruction.create_reg_reg(c128, XMM_REGS[d], src_x))
        out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[t1], 1))
        out.extend([restore_ymm(t1, 1), restore_ymm(t0, 0)])
        return out, label_base

    # 8. Variable shifts: VPSLLVD, VPSRLVD, VPSRAVD, VPSLLVQ, VPSRLVQ (128-bit & 256-bit)
    if mnem in ('VPSLLVD', 'VPSRLVD', 'VPSRAVD', 'VPSLLVQ', 'VPSRLVQ'):
        is_ymm = '_YMM_' in cname
        is_q = mnem.endswith('Q')
        shift_map = {
            'VPSLLVD': Code.VEX_VPSLLD_XMM_XMM_XMMM128,
            'VPSRLVD': Code.VEX_VPSRLD_XMM_XMM_XMMM128,
            'VPSRAVD': Code.VEX_VPSRAD_XMM_XMM_XMMM128,
            'VPSLLVQ': Code.VEX_VPSLLQ_XMM_XMM_XMMM128,
            'VPSRLVQ': Code.VEX_VPSRLQ_XMM_XMM_XMMM128,
        }
        c_sh = shift_map[mnem]
        c_bl = Code.VEX_VBLENDPD_XMM_XMM_XMMM128_IMM8 if is_q else Code.VEX_VBLENDPS_XMM_XMM_XMMM128_IMM8
        d = REG_TO_VEC_IDX[insn.op0_register]
        s1 = REG_TO_VEC_IDX[insn.op1_register]
        t0, t1, t2 = pick_vec_temps(insn, 3)
        out = [save_ymm(t0, 0), save_ymm(t1, 1), save_ymm(t2, 2)]
        if not is_ymm:
            if insn.op2_kind == OpKind.MEMORY:
                out.append(Instruction.create_reg_mem(Code.VEX_VMOVDQU_XMM_XMMM128, XMM_REGS[t2], extract_mem(insn)))
                cnt_x = XMM_REGS[t2]
            elif REG_TO_VEC_IDX[insn.op2_register] == d:
                out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_XMM_XMMM128, XMM_REGS[t2], XMM_REGS[d]))
                cnt_x = XMM_REGS[t2]
            else:
                cnt_x = insn.op2_register
            val_x = XMM_REGS[s1]
            out.extend(lower_var_shift_128(c_sh, c_bl, is_q, XMM_REGS[d], val_x, cnt_x, XMM_REGS[t0], XMM_REGS[t1]))
        else:
            # Spill op2 (256b) to gs:[0x00] so t2 is free to hold high/low halves cleanly
            if insn.op2_kind == OpKind.MEMORY:
                out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_YMM_YMMM256, YMM_REGS[t2], extract_mem(insn)))
            else:
                out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_YMM_YMMM256, YMM_REGS[t2], insn.op2_register))
            out.append(Instruction.create_mem_reg(Code.VEX_VMOVUPS_YMMM256_YMM, gs_mem(0x00), YMM_REGS[t2]))
            # Extract s1_hi into XMM[t2] first, shift high half into gs:[0x10], then shift low half into XMM[d], then insert!
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t2], YMM_REGS[s1], 1))
            # Wait: we need cnt_hi in a register too -> spill s1_hi to gs:[0x00] AFTER loading cnt_hi into XMM[t2]?
            # Look: gs:[0x00..0x0F] = cnt_lo, gs:[0x10..0x1F] = cnt_hi!
            # If s1 == d, writing XMM[d] first would destroy YMM[s1] upper 128 bits, so we DO high half first into XMM[t2] if we have a reg for cnt_hi:
            # Save s1_lo to gs:[0x10] AFTER reading cnt_hi into XMM[t2]!
            out = [save_ymm(t0, 0), save_ymm(t1, 1), save_ymm(t2, 2)]
            if insn.op2_kind == OpKind.MEMORY:
                out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_YMM_YMMM256, YMM_REGS[t0], extract_mem(insn)))
            else:
                out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_YMM_YMMM256, YMM_REGS[t0], insn.op2_register))
            # Save cnt_lo at gs:[0x00], extract cnt_hi -> XMM[t2]
            out.append(Instruction.create_mem_reg(Code.VEX_VMOVUPS_XMMM128_XMM, gs_mem(0x00), XMM_REGS[t0]))
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t2], YMM_REGS[t0], 1))
            # Save s1_lo at gs:[0x10], extract s1_hi -> XMM[d]
            out.append(Instruction.create_mem_reg(Code.VEX_VMOVUPS_XMMM128_XMM, gs_mem(0x10), XMM_REGS[s1]))
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[d], YMM_REGS[s1], 1))
            # High half: val = XMM[d], cnt = XMM[t2], scratch = (t0, t1), output -> XMM[t2]!
            out.extend(lower_var_shift_128(c_sh, c_bl, is_q, XMM_REGS[t2], XMM_REGS[d], XMM_REGS[t2], XMM_REGS[t0], XMM_REGS[t1]))
            # Wait: inside lower_var_shift_128, cnt_x is read on lanes 1..3 so dst_x MUST NOT equal cnt_x! Output to XMM[d] instead, then move XMM[d] -> XMM[t2]!
            out = out[:-len(lower_var_shift_128(c_sh, c_bl, is_q, XMM_REGS[t2], XMM_REGS[d], XMM_REGS[t2], XMM_REGS[t0], XMM_REGS[t1]))]
            out.extend(lower_var_shift_128(c_sh, c_bl, is_q, XMM_REGS[d], XMM_REGS[d], XMM_REGS[t2], XMM_REGS[t0], XMM_REGS[t1]))
            out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_XMM_XMMM128, XMM_REGS[t2], XMM_REGS[d]))  # t2 = res_hi!
            # Low half: load val_lo -> XMM[d], cnt_lo -> gs:[0x00].. wait need cnt_lo in reg: we only need 2 scratch regs if val_lo != scratch!
            # Wait: t2 holds res_hi -> spill res_hi to gs:[0x10] after loading val_lo into XMM[d] and cnt_lo into XMM[t2]!
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_XMM_XMMM128, XMM_REGS[d], gs_mem(0x10)))  # d = val_lo
            out.append(Instruction.create_mem_reg(Code.VEX_VMOVUPS_XMMM128_XMM, gs_mem(0x10), XMM_REGS[t2]))  # gs:[0x10] = res_hi
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVUPS_XMM_XMMM128, XMM_REGS[t2], gs_mem(0x00)))  # t2 = cnt_lo
            out.extend(lower_var_shift_128(c_sh, c_bl, is_q, XMM_REGS[d], XMM_REGS[d], XMM_REGS[t2], XMM_REGS[t0], XMM_REGS[t1]))
            out.append(Instruction.create_reg_reg_mem_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], gs_mem(0x10), 1))
        out.extend([restore_ymm(t2, 2), restore_ymm(t1, 1), restore_ymm(t0, 0)])
        return out, label_base

    # 9. 256-bit VPBLENDVB ymm1, ymm2, ymm3/m256, ymm4
    if cname == 'VEX_VPBLENDVB_YMM_YMM_YMMM256_YMM':
        d = REG_TO_VEC_IDX[insn.op0_register]
        s1 = REG_TO_VEC_IDX[insn.op1_register]
        s3 = REG_TO_VEC_IDX[insn.op3_register]
        t0, t1, t2 = pick_vec_temps(insn, 3)
        out = [save_ymm(t0, 0), save_ymm(t1, 1), save_ymm(t2, 2)]
        # Extract high 128b of s1 -> t0, op2 -> t1, s3 -> t2 BEFORE touching XMM[d]!
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t0], YMM_REGS[s1], 1))
        if insn.op2_kind == OpKind.MEMORY:
            mem = extract_mem(insn)
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVDQU_XMM_XMMM128, XMM_REGS[t1], extract_mem(insn, 16)))
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t2], YMM_REGS[s3], 1))
            out.append(Instruction.create_reg_reg_reg_reg(Code.VEX_VPBLENDVB_XMM_XMM_XMMM128_XMM, XMM_REGS[t0], XMM_REGS[t0], XMM_REGS[t1], XMM_REGS[t2]))
            out.append(Instruction.create_reg_reg_mem_reg(Code.VEX_VPBLENDVB_XMM_XMM_XMMM128_XMM, XMM_REGS[d], XMM_REGS[s1], mem, XMM_REGS[s3]))
        else:
            s2 = REG_TO_VEC_IDX[insn.op2_register]
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t1], YMM_REGS[s2], 1))
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t2], YMM_REGS[s3], 1))
            out.append(Instruction.create_reg_reg_reg_reg(Code.VEX_VPBLENDVB_XMM_XMM_XMMM128_XMM, XMM_REGS[t0], XMM_REGS[t0], XMM_REGS[t1], XMM_REGS[t2]))
            out.append(Instruction.create_reg_reg_reg_reg(Code.VEX_VPBLENDVB_XMM_XMM_XMMM128_XMM, XMM_REGS[d], XMM_REGS[s1], XMM_REGS[s2], XMM_REGS[s3]))
        out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[t0], 1))
        out.extend([restore_ymm(t2, 2), restore_ymm(t1, 1), restore_ymm(t0, 0)])
        return out, label_base

    # 10. All 2x128-bit in-lane binary AVX2 ops (including imm8 variants & shifts)
    if '_YMM_' in cname and mnem in INLANE_256_BIN:
        c128 = INLANE_256_BIN[mnem]
        d = REG_TO_VEC_IDX[insn.op0_register]
        s1 = REG_TO_VEC_IDX[insn.op1_register]
        # Fast path for all-ones idiom: vpcmpeq* ymmX, ymmX, ymmX!
        if mnem.startswith('VPCMPEQ') and insn.op2_kind == OpKind.REGISTER and REG_TO_VEC_IDX[insn.op2_register] == s1:
            return [
                Instruction.create_reg_reg_reg(c128, XMM_REGS[d], XMM_REGS[d], XMM_REGS[d]),
                Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[d], 1),
            ], label_base
        t0, t1 = pick_vec_temps(insn, 2)
        out = [save_ymm(t0, 0), save_ymm(t1, 1)]
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t0], YMM_REGS[s1], 1))
        if insn.op2_kind == OpKind.MEMORY:
            mem = extract_mem(insn)
            # Note: if mem is RIP-relative, extract_mem(insn, 16) adds +16 to target IP cleanly!
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVDQU_XMM_XMMM128, XMM_REGS[t1], extract_mem(insn, 16)))
            out.append(Instruction.create_reg_reg_reg(c128, XMM_REGS[t0], XMM_REGS[t0], XMM_REGS[t1]))
            out.append(Instruction.create_reg_reg_mem(c128, XMM_REGS[d], XMM_REGS[s1], mem))
        else:
            s2 = REG_TO_VEC_IDX[insn.op2_register]
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t1], YMM_REGS[s2], 1))
            out.append(Instruction.create_reg_reg_reg(c128, XMM_REGS[t0], XMM_REGS[t0], XMM_REGS[t1]))
            out.append(Instruction.create_reg_reg_reg(c128, XMM_REGS[d], XMM_REGS[s1], XMM_REGS[s2]))
        out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[t0], 1))
        out.extend([restore_ymm(t1, 1), restore_ymm(t0, 0)])
        return out, label_base

    if '_YMM_' in cname and mnem in INLANE_256_SHUF_IMM:
        c128 = INLANE_256_SHUF_IMM[mnem]
        d = REG_TO_VEC_IDX[insn.op0_register]
        imm = insn.immediate8
        t0 = pick_vec_temps(insn, 1)[0]
        out = [save_ymm(t0, 0)]
        if insn.op1_kind == OpKind.MEMORY:
            mem = extract_mem(insn)
            out.append(Instruction.create_reg_mem_u32(c128, XMM_REGS[t0], extract_mem(insn, 16), imm))
            out.append(Instruction.create_reg_mem_u32(c128, XMM_REGS[d], mem, imm))
        else:
            s1 = REG_TO_VEC_IDX[insn.op1_register]
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t0], YMM_REGS[s1], 1))
            out.append(Instruction.create_reg_reg_u32(c128, XMM_REGS[t0], XMM_REGS[t0], imm))
            out.append(Instruction.create_reg_reg_u32(c128, XMM_REGS[d], XMM_REGS[s1], imm))
        out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[t0], 1))
        out.append(restore_ymm(t0, 0))
        return out, label_base

    if '_YMM_' in cname and mnem in INLANE_256_BIN_IMM:
        c128 = INLANE_256_BIN_IMM[mnem]
        d = REG_TO_VEC_IDX[insn.op0_register]
        s1 = REG_TO_VEC_IDX[insn.op1_register]
        imm = insn.immediate8
        t0, t1 = pick_vec_temps(insn, 2)
        out = [save_ymm(t0, 0), save_ymm(t1, 1)]
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t0], YMM_REGS[s1], 1))
        if insn.op2_kind == OpKind.MEMORY:
            mem = extract_mem(insn)
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVDQU_XMM_XMMM128, XMM_REGS[t1], extract_mem(insn, 16)))
            out.append(Instruction.create_reg_reg_reg_u32(c128, XMM_REGS[t0], XMM_REGS[t0], XMM_REGS[t1], imm))
            out.append(Instruction.create_reg_reg_mem_u32(c128, XMM_REGS[d], XMM_REGS[s1], mem, imm))
        else:
            s2 = REG_TO_VEC_IDX[insn.op2_register]
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t1], YMM_REGS[s2], 1))
            out.append(Instruction.create_reg_reg_reg_u32(c128, XMM_REGS[t0], XMM_REGS[t0], XMM_REGS[t1], imm))
            out.append(Instruction.create_reg_reg_reg_u32(c128, XMM_REGS[d], XMM_REGS[s1], XMM_REGS[s2], imm))
        out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[t0], 1))
        out.extend([restore_ymm(t1, 1), restore_ymm(t0, 0)])
        return out, label_base

    if '_YMM_' in cname and mnem in SHIFT_256_IMM and insn.op2_kind not in (OpKind.REGISTER, OpKind.MEMORY):
        c128 = SHIFT_256_IMM[mnem]
        d = REG_TO_VEC_IDX[insn.op0_register]
        s1 = REG_TO_VEC_IDX[insn.op1_register]
        imm = insn.immediate8
        t0 = pick_vec_temps(insn, 1)[0]
        out = [
            save_ymm(t0, 0),
            Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t0], YMM_REGS[s1], 1),
            Instruction.create_reg_reg_u32(c128, XMM_REGS[t0], XMM_REGS[t0], imm),
            Instruction.create_reg_reg_u32(c128, XMM_REGS[d], XMM_REGS[s1], imm),
            Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[t0], 1),
            restore_ymm(t0, 0),
        ]
        return out, label_base

    if '_YMM_' in cname and mnem in SHIFT_256_XMM:
        c128 = SHIFT_256_XMM[mnem]
        d = REG_TO_VEC_IDX[insn.op0_register]
        s1 = REG_TO_VEC_IDX[insn.op1_register]
        t0, t1 = pick_vec_temps(insn, 2)
        out = [save_ymm(t0, 0), save_ymm(t1, 1)]
        if insn.op2_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVDQU_XMM_XMMM128, XMM_REGS[t1], extract_mem(insn)))
            cnt_x = XMM_REGS[t1]
        elif REG_TO_VEC_IDX[insn.op2_register] == d:
            out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_XMM_XMMM128, XMM_REGS[t1], XMM_REGS[d]))
            cnt_x = XMM_REGS[t1]
        else:
            cnt_x = insn.op2_register
        out.append(Instruction.create_reg_reg_u32(Code.VEX_VEXTRACTF128_XMMM128_YMM_IMM8, XMM_REGS[t0], YMM_REGS[s1], 1))
        out.append(Instruction.create_reg_reg_reg(c128, XMM_REGS[t0], XMM_REGS[t0], cnt_x))
        out.append(Instruction.create_reg_reg_reg(c128, XMM_REGS[d], XMM_REGS[s1], cnt_x))
        out.append(Instruction.create_reg_reg_reg_u32(Code.VEX_VINSERTF128_YMM_YMM_XMMM128_IMM8, YMM_REGS[d], YMM_REGS[d], XMM_REGS[t0], 1))
        out.extend([restore_ymm(t1, 1), restore_ymm(t0, 0)])
        return out, label_base

    # 11. Unmasked EVEX 128-bit VPMINSQ / VPMAXSQ / VPMINUQ / VPMAXUQ (in libHttpClient.GDK.dll)
    if cname.startswith('EVEX_VP') and mnem in ('VPMINSQ', 'VPMAXSQ', 'VPMINUQ', 'VPMAXUQ'):
        is_unsigned = mnem.endswith('UQ')
        is_max = 'MAX' in mnem
        d = REG_TO_VEC_IDX[insn.op0_register]
        s1 = REG_TO_VEC_IDX[insn.op1_register]
        t0, t1, t2 = pick_vec_temps(insn, 3)
        out = [save_ymm(t0, 0), save_ymm(t1, 1), save_ymm(t2, 2)]
        out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_XMM_XMMM128, XMM_REGS[t0], XMM_REGS[s1]))
        if insn.op2_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(Code.VEX_VMOVDQU_XMM_XMMM128, XMM_REGS[t1], extract_mem(insn)))
        else:
            out.append(Instruction.create_reg_reg(Code.VEX_VMOVAPS_XMM_XMMM128, XMM_REGS[t1], insn.op2_register))
        if is_unsigned:
            # Flip bit 63 on copies for signed VPCMPGTQ comparison!
            out.append(Instruction.create_reg_reg_reg(Code.VEX_VPCMPEQQ_XMM_XMM_XMMM128, XMM_REGS[t2], XMM_REGS[t2], XMM_REGS[t2]))
            out.append(Instruction.create_reg_reg_u32(Code.VEX_VPSLLQ_XMM_XMM_IMM8, XMM_REGS[t2], XMM_REGS[t2], 63))
            out.append(Instruction.create_reg_reg_reg(Code.VEX_VPXOR_XMM_XMM_XMMM128, XMM_REGS[d], XMM_REGS[t0], XMM_REGS[t2]))
            out.append(Instruction.create_reg_reg_reg(Code.VEX_VPXOR_XMM_XMM_XMMM128, XMM_REGS[t2], XMM_REGS[t1], XMM_REGS[t2]))
            out.append(Instruction.create_reg_reg_reg(Code.VEX_VPCMPGTQ_XMM_XMM_XMMM128, XMM_REGS[t2], XMM_REGS[d], XMM_REGS[t2]))
        else:
            out.append(Instruction.create_reg_reg_reg(Code.VEX_VPCMPGTQ_XMM_XMM_XMMM128, XMM_REGS[t2], XMM_REGS[t0], XMM_REGS[t1]))
        # t2 = all-1s where s1 > op2! For MAX: blend(op2, s1, mask=s1>op2); for MIN: blend(s1, op2, mask=s1>op2)!
        if is_max:
            out.append(Instruction.create_reg_reg_reg_reg(Code.VEX_VBLENDVPD_XMM_XMM_XMMM128_XMM, XMM_REGS[d], XMM_REGS[t1], XMM_REGS[t0], XMM_REGS[t2]))
        else:
            out.append(Instruction.create_reg_reg_reg_reg(Code.VEX_VBLENDVPD_XMM_XMM_XMMM128_XMM, XMM_REGS[d], XMM_REGS[t0], XMM_REGS[t1], XMM_REGS[t2]))
        out.extend([restore_ymm(t2, 2), restore_ymm(t1, 1), restore_ymm(t0, 0)])
        return out, label_base

    # 12. AMD SSE4a INSERTQ xmm1, xmm2, imm8(len), imm8(idx) (leaves EFLAGS untouched; zeroes high 64b like Zen/VIctory)
    if cname == 'INSERTQ_XMM_XMM_IMM8_IMM8':
        d = REG_TO_VEC_IDX[insn.op0_register]
        s = REG_TO_VEC_IDX[insn.op1_register]
        length = insn.immediate8 & 63
        if length == 0:
            length = 64
        idx = insn.immediate8_2nd & 63
        ones = (1 << 64) - 1 if length >= 64 else (1 << length) - 1
        mask = (ones << idx) & ((1 << 64) - 1)
        not_mask = (~mask) & ((1 << 64) - 1)
        # Convert u64 to signed i64 for create_reg_i64
        s_ones = ones - (1 << 64) if ones >= (1 << 63) else ones
        s_mask = mask - (1 << 64) if mask >= (1 << 63) else mask
        s_not_mask = not_mask - (1 << 64) if not_mask >= (1 << 63) else not_mask
        out = [
            save_gpr(0, 0),
            save_gpr(1, 1),
            save_gpr(2, 2),
        ]
        out.extend(save_flags_into_eax())
        out.append(Instruction.create_reg_reg(Code.MOV_R32_RM32, Register.EDX, Register.EAX))  # save flags in EDX!
        out.append(Instruction.create_reg_reg(Code.VEX_VMOVQ_RM64_XMM, Register.RAX, XMM_REGS[d]))  # rax = dst_lo
        out.append(Instruction.create_reg_reg(Code.VEX_VMOVQ_RM64_XMM, Register.RCX, XMM_REGS[s]))  # rcx = src_lo
        # Compute ((rcx & ones) << idx) & mask
        out.append(Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(0x18), Register.RDX))
        out.append(Instruction.create_reg_i64(Code.MOV_R64_IMM64, Register.RDX, s_ones))
        out.append(Instruction.create_reg_reg(Code.AND_RM64_R64, Register.RCX, Register.RDX))
        if idx > 0:
            out.append(Instruction.create_reg_u32(Code.SHL_RM64_IMM8, Register.RCX, idx))
        out.append(Instruction.create_reg_i64(Code.MOV_R64_IMM64, Register.RDX, s_mask))
        out.append(Instruction.create_reg_reg(Code.AND_RM64_R64, Register.RCX, Register.RDX))
        out.append(Instruction.create_reg_i64(Code.MOV_R64_IMM64, Register.RDX, s_not_mask))
        out.append(Instruction.create_reg_reg(Code.AND_RM64_R64, Register.RAX, Register.RDX))
        out.append(Instruction.create_reg_reg(Code.OR_RM64_R64, Register.RAX, Register.RCX))
        # Write low qword, preserve upper YMM? Note: legacy SSE4a INSERTQ leaves XMM[127:64] unmodified on real AMD (undefined in spec, unmodified in silicon; VIctory VEH zeros high).
        # Using VEX_VPINSRQ preserves XMM[127:64] or MOVQ_XMM_RM64 (legacy SSE2 movq xmm, r64) preserves YMM[255:128] and zeros XMM[127:64]!
        out.append(Instruction.create_reg_reg(Code.VEX_VMOVQ_XMM_RM64, XMM_REGS[d], Register.RAX))
        out.append(Instruction.create_reg_mem(Code.MOV_R64_RM64, Register.RAX, gs_mem(0x18)))
        out.extend(restore_flags_from_eax())
        out.extend([restore_gpr(2, 2), restore_gpr(1, 1), restore_gpr(0, 0)])
        return out, label_base

    # 13. MOVBE (16/32/64 load & store, ZERO flags modified!)
    if mnem == 'MOVBE':
        if insn.op0_kind == OpKind.REGISTER:
            d = REG_TO_GPR_IDX[insn.op0_register]
            mem = extract_mem(insn)
            if '_R64_' in cname:
                return [
                    Instruction.create_reg_mem(Code.MOV_R64_RM64, GPR64_REGS[d], mem),
                    Instruction.create_reg(Code.BSWAP_R64, GPR64_REGS[d]),
                ], label_base
            elif '_R32_' in cname:
                return [
                    Instruction.create_reg_mem(Code.MOV_R32_RM32, GPR32_REGS[d], mem),
                    Instruction.create_reg(Code.BSWAP_R32, GPR32_REGS[d]),
                ], label_base
            else:  # R16_M16: xchg al, ah modifies NO flags!
                out = []
                if d == 0:
                    # Wait: loading AX must preserve RAX[63:16]!
                    t = 1 if not mem_uses_gpr(insn, 1) else 2
                    out.append(save_gpr(t, 0))
                    out.append(Instruction.create_reg_mem(Code.MOVZX_R32_RM16, GPR32_REGS[t], mem))
                    out.append(save_gpr(0, 1))
                    out.append(Instruction.create_reg_reg(Code.MOV_R32_RM32, Register.EAX, GPR32_REGS[t]))
                    out.append(Instruction.create_reg_reg(Code.XCHG_RM8_R8, Register.AL, Register.AH))
                    out.append(Instruction.create_mem_reg(Code.MOV_RM16_R16, gs_mem(0x08), Register.AX))
                    out.append(restore_gpr(0, 1))
                    out.append(restore_gpr(t, 0))
                    return out, label_base
                else:
                    # Save RAX after reading [mem] if [mem] uses RAX!
                    t = 1 if mem_uses_gpr(insn, 0) else None
                    if t is not None:
                        out.append(save_gpr(t, 0))
                        out.append(Instruction.create_reg_mem(Code.MOVZX_R32_RM16, GPR32_REGS[t], mem))
                        out.append(save_gpr(0, 1))
                        out.append(Instruction.create_reg_reg(Code.MOV_R32_RM32, Register.EAX, GPR32_REGS[t]))
                    else:
                        out.append(save_gpr(0, 1))
                        out.append(Instruction.create_reg_mem(Code.MOVZX_R32_RM16, Register.EAX, mem))
                    out.append(Instruction.create_reg_reg(Code.XCHG_RM8_R8, Register.AL, Register.AH))
                    out.append(Instruction.create_reg_reg(Code.MOV_R16_RM16, GPR16_REGS[d], Register.AX))
                    out.append(restore_gpr(0, 1))
                    if t is not None:
                        out.append(restore_gpr(t, 0))
                    return out, label_base
        else:  # Store M16/32/64, R16/32/64
            s = REG_TO_GPR_IDX[insn.op1_register]
            mem = extract_mem(insn)
            used_mem = {REG_TO_GPR_IDX[r] for r in (insn.memory_base, insn.memory_index) if r in REG_TO_GPR_IDX}
            if '_M64_' in cname:
                t = pick_gpr_temps(used_mem, 1)[0]
                return [
                    save_gpr(t, 0),
                    Instruction.create_reg_reg(Code.MOV_R64_RM64, GPR64_REGS[t], GPR64_REGS[s]),
                    Instruction.create_reg(Code.BSWAP_R64, GPR64_REGS[t]),
                    Instruction.create_mem_reg(Code.MOV_RM64_R64, mem, GPR64_REGS[t]),
                    restore_gpr(t, 0),
                ], label_base
            elif '_M32_' in cname:
                t = pick_gpr_temps(used_mem, 1)[0]
                return [
                    save_gpr(t, 0),
                    Instruction.create_reg_reg(Code.MOV_R32_RM32, GPR32_REGS[t], GPR32_REGS[s]),
                    Instruction.create_reg(Code.BSWAP_R32, GPR32_REGS[t]),
                    Instruction.create_mem_reg(Code.MOV_RM32_R32, mem, GPR32_REGS[t]),
                    restore_gpr(t, 0),
                ], label_base
            else:  # M16_R16
                # Compute effective address into scratch GPR `ta` first so RAX can safely do xchg al, ah!
                ta = pick_gpr_temps({0, s}, 1)[0]
                out = [
                    save_gpr(ta, 0),
                    save_gpr(0, 1),
                ]
                # Read s BEFORE modifying RAX, and compute LEA of mem BEFORE modifying RAX!
                out.append(Instruction.create_reg_mem(Code.LEA_R64_M, GPR64_REGS[ta], mem))
                if s != 0:
                    out.append(Instruction.create_reg_reg(Code.MOVZX_R32_RM16, Register.EAX, GPR16_REGS[s]))
                out.append(Instruction.create_reg_reg(Code.XCHG_RM8_R8, Register.AL, Register.AH))
                out.append(Instruction.create_mem_reg(Code.MOV_RM16_R16, MemoryOperand(GPR64_REGS[ta]), Register.AX))
                out.extend([restore_gpr(0, 1), restore_gpr(ta, 0)])
                return out, label_base

    # 14. BMI1: ANDN, BEXTR, BLSR, BLSI, BLSMSK, TZCNT; LZCNT
    if mnem == 'ANDN':
        is64 = '_R64_' in cname
        R = GPR64_REGS if is64 else GPR32_REGS
        c_mov_rr = Code.MOV_R64_RM64 if is64 else Code.MOV_R32_RM32
        c_mov_rm = Code.MOV_R64_RM64 if is64 else Code.MOV_R32_RM32
        c_not = Code.NOT_RM64 if is64 else Code.NOT_RM32
        c_and_rr = Code.AND_R64_RM64 if is64 else Code.AND_R32_RM32
        c_and_rm = Code.AND_R64_RM64 if is64 else Code.AND_R32_RM32
        d = REG_TO_GPR_IDX[insn.op0_register]
        s1 = REG_TO_GPR_IDX[insn.op1_register]
        if insn.op2_kind == OpKind.REGISTER:
            s2 = REG_TO_GPR_IDX[insn.op2_register]
            if d != s2:
                out = []
                if d != s1:
                    out.append(Instruction.create_reg_reg(c_mov_rr, R[d], R[s1]))
                out.append(Instruction.create_reg(c_not, R[d]))
                out.append(Instruction.create_reg_reg(c_and_rr, R[d], R[s2]))
                return out, label_base
        elif not mem_uses_gpr(insn, d):
            out = []
            if d != s1:
                out.append(Instruction.create_reg_reg(c_mov_rr, R[d], R[s1]))
            out.append(Instruction.create_reg(c_not, R[d]))
            out.append(Instruction.create_reg_mem(c_and_rm, R[d], extract_mem(insn)))
            return out, label_base
        # General aliasing path (mov restore does NOT touch flags set by AND!)
        t = pick_gpr_temps({d, s1}, 1)[0]
        out = [save_gpr(t, 0)]
        if insn.op2_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(c_mov_rm, R[t], extract_mem(insn)))
        else:
            out.append(Instruction.create_reg_reg(c_mov_rr, R[t], R[REG_TO_GPR_IDX[insn.op2_register]]))
        if d != s1:
            out.append(Instruction.create_reg_reg(c_mov_rr, R[d], R[s1]))
        out.append(Instruction.create_reg(c_not, R[d]))
        out.append(Instruction.create_reg_reg(c_and_rr, R[d], R[t]))
        out.append(restore_gpr(t, 0))
        return out, label_base

    if mnem in ('TZCNT', 'LZCNT'):
        is64 = '_R64_' in cname
        is16 = '_R16_' in cname
        width = 64 if is64 else (16 if is16 else 32)
        R = GPR64_REGS if is64 else (GPR16_REGS if is16 else GPR32_REGS)
        d = REG_TO_GPR_IDX[insn.op0_register]
        t = pick_gpr_temps({d}, 1)[0]
        lbl_zero, lbl_done = label_base, label_base + 1
        out = [save_gpr(t, 0)]
        if insn.op1_kind == OpKind.MEMORY:
            c_ld = Code.MOV_R64_RM64 if is64 else (Code.MOV_R16_RM16 if is16 else Code.MOV_R32_RM32)
            out.append(Instruction.create_reg_mem(c_ld, R[t], extract_mem(insn)))
        else:
            c_mv = Code.MOV_R64_RM64 if is64 else (Code.MOV_R16_RM16 if is16 else Code.MOV_R32_RM32)
            out.append(Instruction.create_reg_reg(c_mv, R[t], R[REG_TO_GPR_IDX[insn.op1_register]]))
        c_test = Code.TEST_RM64_R64 if is64 else (Code.TEST_RM16_R16 if is16 else Code.TEST_RM32_R32)
        out.append(Instruction.create_reg_reg(c_test, R[t], R[t]))
        out.append(Instruction.create_branch(Code.JE_REL8_64, lbl_zero))
        if mnem == 'TZCNT':
            c_bsf = Code.BSF_R64_RM64 if is64 else (Code.BSF_R16_RM16 if is16 else Code.BSF_R32_RM32)
            out.append(Instruction.create_reg_reg(c_bsf, R[d], R[t]))
            out.append(Instruction.create_reg_reg(c_test, R[d], R[d]))  # CF=0, OF=0, ZF=(dst==0)
        else:
            c_bsr = Code.BSR_R64_RM64 if is64 else (Code.BSR_R16_RM16 if is16 else Code.BSR_R32_RM32)
            c_xor = Code.XOR_RM64_IMM8 if is64 else (Code.XOR_RM16_IMM8 if is16 else Code.XOR_RM32_IMM8)
            out.append(Instruction.create_reg_reg(c_bsr, R[d], R[t]))
            out.append(Instruction.create_reg_i32(c_xor, R[d], width - 1))  # (W-1)^bsr == (W-1)-bsr, CF=0, OF=0, ZF=(dst==0)!
        out.append(Instruction.create_branch(Code.JMP_REL8_64, lbl_done))
        c_mi = Code.MOV_R64_IMM64 if is64 else (Code.MOV_R16_IMM16 if is16 else Code.MOV_R32_IMM32)
        z_ins = Instruction.create_reg_i64(c_mi, R[d], width) if is64 else Instruction.create_reg_i32(c_mi, R[d], width)
        z_ins.ip = lbl_zero
        out.append(z_ins)
        out.append(Instruction.create_reg_reg(c_test, R[d], R[d]))  # ZF=0, OF=0
        out.append(Instruction.create(Code.STC))  # CF=1!
        r_ins = restore_gpr(t, 0)
        r_ins.ip = lbl_done
        out.append(r_ins)
        return out, label_base + 2

    if mnem in ('BLSR', 'BLSI', 'BLSMSK'):
        is64 = '_R64_' in cname
        R = GPR64_REGS if is64 else GPR32_REGS
        c_mv = Code.MOV_R64_RM64 if is64 else Code.MOV_R32_RM32
        c_test = Code.TEST_RM64_R64 if is64 else Code.TEST_RM32_R32
        c_sub = Code.SUB_RM64_IMM8 if is64 else Code.SUB_RM32_IMM8
        c_sub_rr = Code.SUB_R64_RM64 if is64 else Code.SUB_R32_RM32
        c_and = Code.AND_R64_RM64 if is64 else Code.AND_R32_RM32
        c_xor = Code.XOR_R64_RM64 if is64 else Code.XOR_R32_RM32
        d = REG_TO_GPR_IDX[insn.op0_register]
        t = pick_gpr_temps({d}, 1)[0]
        lbl_zero, lbl_done = label_base, label_base + 1
        out = [save_gpr(t, 0)]
        if insn.op1_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(c_mv, R[t], extract_mem(insn)))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[t], R[REG_TO_GPR_IDX[insn.op1_register]]))
        out.append(Instruction.create_reg_reg(c_test, R[t], R[t]))
        out.append(Instruction.create_branch(Code.JE_REL8_64, lbl_zero))
        if mnem == 'BLSR':
            out.append(Instruction.create_reg_reg(c_mv, R[d], R[t]))
            out.append(Instruction.create_reg_i32(c_sub, R[d], 1))
            out.append(Instruction.create_reg_reg(c_and, R[d], R[t]))  # CF=0, OF=0, ZF, SF
            out.append(Instruction.create_branch(Code.JMP_REL8_64, lbl_done))
            z = Instruction.create_reg_reg(c_xor, R[d], R[d])  # dst=0, ZF=1, SF=0, OF=0
            z.ip = lbl_zero
            out.extend([z, Instruction.create(Code.STC)])  # CF=1
        elif mnem == 'BLSI':
            out.append(Instruction.create_reg_reg(c_xor, R[d], R[d]))
            out.append(Instruction.create_reg_reg(c_sub_rr, R[d], R[t]))
            out.append(Instruction.create_reg_reg(c_and, R[d], R[t]))
            out.append(Instruction.create(Code.STC))  # src!=0 -> CF=1!
            out.append(Instruction.create_branch(Code.JMP_REL8_64, lbl_done))
            z = Instruction.create_reg_reg(c_xor, R[d], R[d])  # src==0 -> dst=0, ZF=1, SF=0, OF=0, CF=0!
            z.ip = lbl_zero
            out.append(z)
        else:  # BLSMSK
            out.append(Instruction.create_reg_reg(c_mv, R[d], R[t]))
            out.append(Instruction.create_reg_i32(c_sub, R[d], 1))
            out.append(Instruction.create_reg_reg(c_xor, R[d], R[t]))  # CF=0, OF=0, ZF=0, SF
            out.append(Instruction.create_branch(Code.JMP_REL8_64, lbl_done))
            z = Instruction.create_reg_reg(c_xor, R[d], R[d])
            z.ip = lbl_zero
            out.extend([z, Instruction.create_reg_i32(c_sub, R[d], 1)])  # 0 - 1 = -1: CF=1, OF=0, ZF=0, SF=1!
        r_ins = restore_gpr(t, 0)
        r_ins.ip = lbl_done
        out.append(r_ins)
        return out, label_base + 2

    if mnem == 'BEXTR':
        # dst = (src1 >> start) & ((1 << len) - 1), ZF=(dst==0), CF=0, OF=0
        is64 = '_R64_' in cname
        width = 64 if is64 else 32
        R = GPR64_REGS if is64 else GPR32_REGS
        d = REG_TO_GPR_IDX[insn.op0_register]
        s2 = REG_TO_GPR_IDX[insn.op2_register]
        # Borrow RCX (1) for shifts and RAX/RDX (t0, t1) disjoint from d:
        # Even simpler: save RAX(0), RCX(1), RDX(2) to gs:[0..16], compute result into RAX, write to slot if d in (0,1,2) else R[d], restore, then TEST R[d], R[d]!
        lbl_zero, lbl_after_mask, lbl_done = label_base, label_base + 1, label_base + 2
        out = [save_gpr(0, 0), save_gpr(1, 1), save_gpr(2, 2)]
        # Load src1 -> RAX, src2 -> RDX BEFORE clobbering any of (0,1,2):
        c_mv = Code.MOV_R64_RM64 if is64 else Code.MOV_R32_RM32
        if insn.op1_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(c_mv, GPR64_REGS[0] if is64 else GPR32_REGS[0], extract_mem(insn)))
        else:
            s1 = REG_TO_GPR_IDX[insn.op1_register]
            out.append(Instruction.create_reg_reg(c_mv, R[0], R[s1]))
        # Load src2 from saved slot if s2 == 0 (since RAX may have just been overwritten!), else directly from R[s2]!
        if s2 == 0:
            out.append(Instruction.create_reg_mem(c_mv, R[2], gs_mem(0)))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[2], R[s2]))
        # start = DL (EDX & 0xFF), len = DH ((EDX >> 8) & 0xFF)
        out.append(Instruction.create_reg_reg(Code.MOVZX_R32_RM8, Register.ECX, Register.DL))  # ecx = start
        out.append(Instruction.create_reg_i32(Code.CMP_RM32_IMM8, Register.ECX, width))
        out.append(Instruction.create_branch(Code.JAE_REL8_64, lbl_zero))
        out.append(Instruction.create_reg_reg(Code.SHR_RM64_CL if is64 else Code.SHR_RM32_CL, R[0], Register.CL))
        out.append(Instruction.create_reg_u32(Code.SHR_RM32_IMM8, Register.EDX, 8))
        out.append(Instruction.create_reg_reg(Code.MOVZX_R32_RM8, Register.ECX, Register.DL))  # ecx = len
        out.append(Instruction.create_reg_reg(Code.TEST_RM32_R32, Register.ECX, Register.ECX))
        out.append(Instruction.create_branch(Code.JE_REL8_64, lbl_zero))
        out.append(Instruction.create_reg_i32(Code.CMP_RM32_IMM8, Register.ECX, width))
        out.append(Instruction.create_branch(Code.JAE_REL8_64, lbl_done))
        out.append(Instruction.create_reg_i32(Code.MOV_R32_IMM32, Register.EDX, 1))  # rdx = 1 (zero-extended to 64b!)
        out.append(Instruction.create_reg_reg(Code.SHL_RM64_CL if is64 else Code.SHL_RM32_CL, R[2], Register.CL))
        out.append(Instruction.create_reg_i32(Code.SUB_RM64_IMM8 if is64 else Code.SUB_RM32_IMM8, R[2], 1))
        out.append(Instruction.create_reg_reg(Code.AND_R64_RM64 if is64 else Code.AND_R32_RM32, R[0], R[2]))
        out.append(Instruction.create_branch(Code.JMP_REL8_64, lbl_done))
        z = Instruction.create_reg_reg(Code.XOR_R32_RM32, Register.EAX, Register.EAX)
        z.ip = lbl_zero
        out.append(z)
        # Write RAX result to destination (or its saved slot if d in 0..2), restore 0..2, and TEST R[d], R[d] for exact ZF=(dst==0), CF=0, OF=0!
        if d in (0, 1, 2):
            w = Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(d * 8), Register.RAX)
        else:
            w = Instruction.create_reg_reg(c_mv, R[d], R[0])
        w.ip = lbl_done
        out.append(w)
        out.extend([restore_gpr(2, 2), restore_gpr(1, 1), restore_gpr(0, 0)])
        out.append(Instruction.create_reg_reg(Code.TEST_RM64_R64 if is64 else Code.TEST_RM32_R32, R[d], R[d]))
        return out, label_base + 3

    # 15. BMI2: BZHI (sets ZF, CF, SF, clears OF)
    if mnem == 'BZHI':
        is64 = '_R64_' in cname
        width = 64 if is64 else 32
        R = GPR64_REGS if is64 else GPR32_REGS
        c_mv = Code.MOV_R64_RM64 if is64 else Code.MOV_R32_RM32
        d = REG_TO_GPR_IDX[insn.op0_register]
        s2 = REG_TO_GPR_IDX[insn.op2_register]
        lbl_ge, lbl_done = label_base, label_base + 1
        out = [save_gpr(0, 0), save_gpr(1, 1), save_gpr(2, 2)]
        if insn.op1_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(c_mv, R[0], extract_mem(insn)))
        else:
            s1 = REG_TO_GPR_IDX[insn.op1_register]
            out.append(Instruction.create_reg_reg(c_mv, R[0], R[s1]))
        if s2 == 0:
            out.append(Instruction.create_reg_mem(Code.MOVZX_R32_RM8, Register.ECX, gs_mem(0)))
        else:
            out.append(Instruction.create_reg_reg(Code.MOVZX_R32_RM8, Register.ECX, GPR8_REGS[s2]))
        out.append(Instruction.create_reg_i32(Code.CMP_RM32_IMM8, Register.ECX, width))
        out.append(Instruction.create_branch(Code.JAE_REL8_64, lbl_ge))
        out.append(Instruction.create_reg_i32(Code.MOV_R32_IMM32, Register.EDX, 1))
        out.append(Instruction.create_reg_reg(Code.SHL_RM64_CL if is64 else Code.SHL_RM32_CL, R[2], Register.CL))
        out.append(Instruction.create_reg_i32(Code.SUB_RM64_IMM8 if is64 else Code.SUB_RM32_IMM8, R[2], 1))
        out.append(Instruction.create_reg_reg(Code.AND_R64_RM64 if is64 else Code.AND_R32_RM32, R[0], R[2]))  # CF=0, OF=0, ZF, SF!
        out.append(Instruction.create_branch(Code.JMP_REL8_64, lbl_done))
        ge = Instruction.create_reg_reg(Code.TEST_RM64_R64 if is64 else Code.TEST_RM32_R32, R[0], R[0])  # ZF, SF, OF=0
        ge.ip = lbl_ge
        out.extend([ge, Instruction.create(Code.STC)])  # CF=1!
        if d in (0, 1, 2):
            w = Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(d * 8), Register.RAX)
        else:
            w = Instruction.create_reg_reg(c_mv, R[d], R[0])
        w.ip = lbl_done
        out.append(w)
        out.extend([restore_gpr(2, 2), restore_gpr(1, 1), restore_gpr(0, 0)])
        return out, label_base + 2

    # 16. Flag-preserving BMI2: SHLX, SHRX, SARX, RORX, MULX
    if mnem in ('SHLX', 'SHRX', 'SARX'):
        is64 = '_R64_' in cname
        R = GPR64_REGS if is64 else GPR32_REGS
        c_mv = Code.MOV_R64_RM64 if is64 else Code.MOV_R32_RM32
        sh_map = {
            ('SHLX', True): Code.SHL_RM64_CL, ('SHLX', False): Code.SHL_RM32_CL,
            ('SHRX', True): Code.SHR_RM64_CL, ('SHRX', False): Code.SHR_RM32_CL,
            ('SARX', True): Code.SAR_RM64_CL, ('SARX', False): Code.SAR_RM32_CL,
        }
        d = REG_TO_GPR_IDX[insn.op0_register]
        s2 = REG_TO_GPR_IDX[insn.op2_register]
        out = [save_gpr(0, 0), save_gpr(1, 1), save_gpr(2, 2)]
        # Load src1 -> RDX, count -> RCX before touching RAX with flags!
        if insn.op1_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(c_mv, R[2], extract_mem(insn)))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[2], R[REG_TO_GPR_IDX[insn.op1_register]]))
        if s2 == 2:
            out.append(Instruction.create_reg_mem(Code.MOV_R32_RM32, Register.ECX, gs_mem(2 * 8)))
        else:
            out.append(Instruction.create_reg_reg(Code.MOV_R32_RM32, Register.ECX, GPR32_REGS[s2]))
        out.extend(save_flags_into_eax())
        out.append(Instruction.create_reg_reg(sh_map[(mnem, is64)], R[2], Register.CL))
        out.extend(restore_flags_from_eax())
        if d in (0, 1, 2):
            out.append(Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(d * 8), Register.RDX))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[d], R[2]))
        out.extend([restore_gpr(2, 2), restore_gpr(1, 1), restore_gpr(0, 0)])
        return out, label_base

    if mnem == 'RORX':
        is64 = '_R64_' in cname
        R = GPR64_REGS if is64 else GPR32_REGS
        c_mv = Code.MOV_R64_RM64 if is64 else Code.MOV_R32_RM32
        c_ror = Code.ROR_RM64_IMM8 if is64 else Code.ROR_RM32_IMM8
        d = REG_TO_GPR_IDX[insn.op0_register]
        imm = insn.immediate8
        out = [save_gpr(0, 0), save_gpr(2, 2)]
        if insn.op1_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(c_mv, R[2], extract_mem(insn)))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[2], R[REG_TO_GPR_IDX[insn.op1_register]]))
        out.extend(save_flags_into_eax())
        out.append(Instruction.create_reg_u32(c_ror, R[2], imm))
        out.extend(restore_flags_from_eax())
        if d in (0, 2):
            out.append(Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(d * 8), Register.RDX))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[d], R[2]))
        out.extend([restore_gpr(2, 2), restore_gpr(0, 0)])
        return out, label_base

    if mnem == 'MULX':
        # mulx r_hi(op0), r_lo(op1), src2(op2): unsigned RDX * src2 -> (r_hi, r_lo), EFLAGS untouched!
        is64 = '_R64_' in cname
        R = GPR64_REGS if is64 else GPR32_REGS
        c_mv = Code.MOV_R64_RM64 if is64 else Code.MOV_R32_RM32
        c_mul = Code.MUL_RM64 if is64 else Code.MUL_RM32
        d_hi = REG_TO_GPR_IDX[insn.op0_register]
        d_lo = REG_TO_GPR_IDX[insn.op1_register]
        out = [save_gpr(0, 0), save_gpr(1, 1), save_gpr(2, 2)]
        # Load src2 -> RCX first (before touching RAX/RDX!)
        if insn.op2_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(c_mv, R[1], extract_mem(insn)))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[1], R[REG_TO_GPR_IDX[insn.op2_register]]))
        out.extend(save_flags_into_eax())
        out.append(Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(0x18), Register.RAX))  # save flags EAX
        # Implicit multiplier is RDX/EDX -> move RDX into RAX, MUL RCX -> RDX:RAX!
        out.append(Instruction.create_reg_reg(c_mv, R[0], R[2]))
        out.append(Instruction.create_reg(c_mul, R[1]))
        # Write r_lo FIRST, then r_hi SECOND (per Intel SDM: if d_hi == d_lo, result receives high half!)
        if d_lo in (0, 1, 2):
            out.append(Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(d_lo * 8), Register.RAX))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[d_lo], R[0]))
        if d_hi in (0, 1, 2):
            out.append(Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(d_hi * 8), Register.RDX))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[d_hi], R[2]))
        out.append(Instruction.create_reg_mem(Code.MOV_R64_RM64, Register.RAX, gs_mem(0x18)))
        out.extend(restore_flags_from_eax())
        out.extend([restore_gpr(2, 2), restore_gpr(1, 1), restore_gpr(0, 0)])
        return out, label_base

    # 17. ADX: ADCX (unsigned add + CF -> CF, preserves OF) & ADOX (unsigned add + OF -> OF, preserves CF)
    if mnem in ('ADCX', 'ADOX'):
        is64 = '_R64_' in cname
        R = GPR64_REGS if is64 else GPR32_REGS
        c_mv = Code.MOV_R64_RM64 if is64 else Code.MOV_R32_RM32
        c_adc = Code.ADC_R64_RM64 if is64 else Code.ADC_R32_RM32
        d = REG_TO_GPR_IDX[insn.op0_register]
        out = [save_gpr(0, 0), save_gpr(1, 1), save_gpr(2, 2)]
        # Load src -> RCX, dst -> RDX before touching flags!
        if insn.op1_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(c_mv, R[1], extract_mem(insn)))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[1], R[REG_TO_GPR_IDX[insn.op1_register]]))
        if d in (0, 1):
            out.append(Instruction.create_reg_mem(c_mv, R[2], gs_mem(d * 8)))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[2], R[d]))

        if mnem == 'ADCX':
            out.append(Instruction.create_reg(Code.SETO_RM8, Register.AL))  # AL = old OF (CF untouched!)
            out.append(Instruction.create_reg_reg(c_adc, R[2], R[1]))       # RDX += RCX + old_CF -> new_CF!
            out.append(Instruction.create(Code.LAHF))                       # AH = new flags (new_CF)
            out.extend(restore_flags_from_eax())                            # OF = old_OF, CF = new_CF!
        else:  # ADOX
            out.extend(save_flags_into_eax())                               # AL = old_OF, AH = old_CF
            out.append(Instruction.create_reg(Code.NEG_RM8, Register.AL))   # CF = (old_OF != 0)!
            out.append(Instruction.create_reg_reg(c_adc, R[2], R[1]))       # RDX += RCX + old_OF -> CF = unsigned carry!
            out.append(Instruction.create_reg(Code.SETB_RM8, Register.AL))  # AL = new_OF (unsigned carry!)
            out.extend(restore_flags_from_eax())                            # OF = new_OF, CF = old_CF!

        if d in (0, 1, 2):
            out.append(Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(d * 8), Register.RDX))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[d], R[2]))
        out.extend([restore_gpr(2, 2), restore_gpr(1, 1), restore_gpr(0, 0)])
        return out, label_base

    # 18. BMI2: PEXT & PDEP (iterates only popcnt(mask) times, preserves ALL EFLAGS!)
    if mnem in ('PEXT', 'PDEP'):
        is64 = '_R64_' in cname
        R = GPR64_REGS if is64 else GPR32_REGS
        c_mv = Code.MOV_R64_RM64 if is64 else Code.MOV_R32_RM32
        c_test = Code.TEST_RM64_R64 if is64 else Code.TEST_RM32_R32
        c_neg = Code.NEG_RM64 if is64 else Code.NEG_RM32
        c_and = Code.AND_R64_RM64 if is64 else Code.AND_R32_RM32
        c_or = Code.OR_R64_RM64 if is64 else Code.OR_R32_RM32
        c_add = Code.ADD_R64_RM64 if is64 else Code.ADD_R32_RM32
        c_xor = Code.XOR_R64_RM64 if is64 else Code.XOR_R32_RM32
        c_shr1 = Code.SHR_RM64_1 if is64 else Code.SHR_RM32_1

        d = REG_TO_GPR_IDX[insn.op0_register]
        s1 = REG_TO_GPR_IDX[insn.op1_register]
        lbl_loop, lbl_skip, lbl_done = label_base, label_base + 1, label_base + 2

        # Save RAX(0)->0x00, RCX(1)->0x08, RDX(2)->0x10, R8(8)->0x20, R9(9)->0x28; flags->0x18
        out = [
            save_gpr(0, 0),
            save_gpr(1, 1),
            save_gpr(2, 2),
            Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(0x20), Register.R8),
            Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(0x28), Register.R9),
        ]
        # Load mask (op2) -> RDX first (before clobbering RAX/RCX/R8/R9!)
        if insn.op2_kind == OpKind.MEMORY:
            out.append(Instruction.create_reg_mem(c_mv, R[2], extract_mem(insn)))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[2], R[REG_TO_GPR_IDX[insn.op2_register]]))
        # Load src1 (op1) -> RCX (reading saved RDX slot if s1 == 2!)
        if s1 == 2:
            out.append(Instruction.create_reg_mem(c_mv, R[1], gs_mem(0x10)))
        else:
            out.append(Instruction.create_reg_reg(c_mv, R[1], R[s1]))

        out.extend(save_flags_into_eax())
        out.append(Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(0x18), Register.RAX))

        out.append(Instruction.create_reg_reg(Code.XOR_R32_RM32, Register.EAX, Register.EAX))  # result = 0
        out.append(Instruction.create_reg_i32(Code.MOV_R32_IMM32, Register.R8D, 1))            # bit = 1
        out.append(Instruction.create_reg_reg(c_test, R[2], R[2]))
        out.append(Instruction.create_branch(Code.JE_REL8_64, lbl_done))

        lp = Instruction.create_reg_reg(c_mv, R[9], R[2])  # r9 = mask
        lp.ip = lbl_loop
        out.append(lp)
        out.append(Instruction.create_reg(c_neg, R[9]))
        out.append(Instruction.create_reg_reg(c_and, R[9], R[2]))  # r9 = mask & -mask
        if mnem == 'PEXT':
            out.append(Instruction.create_reg_reg(c_test, R[1], R[9]))
            out.append(Instruction.create_branch(Code.JE_REL8_64, lbl_skip))
            out.append(Instruction.create_reg_reg(c_or, R[0], R[8]))
            sk = Instruction.create_reg_reg(c_add, R[8], R[8])
            sk.ip = lbl_skip
            out.append(sk)
        else:  # PDEP
            out.append(Instruction.create_reg_i32(Code.TEST_RM8_IMM8, Register.CL, 1))
            out.append(Instruction.create_branch(Code.JE_REL8_64, lbl_skip))
            out.append(Instruction.create_reg_reg(c_or, R[0], R[9]))
            sk = Instruction.create_reg(c_shr1, R[1])
            sk.ip = lbl_skip
            out.append(sk)
        out.append(Instruction.create_reg_reg(c_xor, R[2], R[9]))  # mask ^= r9
        out.append(Instruction.create_branch(Code.JNE_REL8_64, lbl_loop))

        slot_map = {0: 0x00, 1: 0x08, 2: 0x10, 8: 0x20, 9: 0x28}
        if d in slot_map:
            dn = Instruction.create_mem_reg(Code.MOV_RM64_R64, gs_mem(slot_map[d]), Register.RAX)
        else:
            dn = Instruction.create_reg_reg(c_mv, R[d], R[0])
        dn.ip = lbl_done
        out.append(dn)
        out.append(Instruction.create_reg_mem(Code.MOV_R64_RM64, Register.RAX, gs_mem(0x18)))
        out.extend(restore_flags_from_eax())
        out.extend([
            Instruction.create_reg_mem(Code.MOV_R64_RM64, Register.R9, gs_mem(0x28)),
            Instruction.create_reg_mem(Code.MOV_R64_RM64, Register.R8, gs_mem(0x20)),
            restore_gpr(2, 2),
            restore_gpr(1, 1),
            restore_gpr(0, 0),
        ])
        return out, label_base + 3

    raise NotImplementedError(f'Unhandled instruction: {cname} ({mnem}): {insn}')
