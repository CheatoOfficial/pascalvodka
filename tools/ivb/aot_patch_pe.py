"""
Static AOT PE32+ Recompiler for GTA VI (Scarlett -> Native Intel Ivy Bridge).
Uses 12-core two-pass parallel compilation:
  Pass 1 (12 cores): Full CFG + jump-table-safe decode of .pdata & leaf-function gaps,
                     computes all in-place rewrites and exact 16B-aligned trampoline sizes.
  Pass 2 (12 cores): Encodes each worker's trampolines at their exact final `.ivb` RVAs.
Writes `victory-ivb-<hash16>.dll` and verifies Windows LoadLibraryExW mapping!
"""

import argparse
import os
import collections
import concurrent.futures as cf
import ctypes
import struct
import sys
import time
from pathlib import Path

# iced_x86 is a pip dependency here: pip install iced_x86==1.21.0
# sibling modules (ivb_lower, dump_exact_codes_and_gaps) are in this directory

from iced_x86 import BlockEncoder, Code, Decoder, FlowControl, Instruction, Mnemonic, OpKind
import ivb_lower

ivb_lower.SCRATCH_BASE = 0x1580

NOP_TABLE = {
    0: b'',
    1: b'\x90',
    2: b'\x66\x90',
    3: b'\x0f\x1f\x00',
    4: b'\x0f\x1f\x40\x00',
    5: b'\x0f\x1f\x44\x00\x00',
    6: b'\x66\x0f\x1f\x44\x00\x00',
    7: b'\x0f\x1f\x80\x00\x00\x00\x00',
    8: b'\x0f\x1f\x84\x00\x00\x00\x00\x00',
    9: b'\x66\x0f\x1f\x84\x00\x00\x00\x00\x00',
}


def make_nops(n: int) -> bytes:
    out = bytearray()
    while n > 9:
        out.extend(NOP_TABLE[9])
        n -= 9
    out.extend(NOP_TABLE[n])
    return bytes(out)


def align_up(val: int, align: int) -> int:
    return (val + align - 1) & ~(align - 1)


def is_static_tls_load(code_slice: bytes) -> bool:
    if len(code_slice) < 9:
        return False
    rex = code_slice[1]
    reg = ((code_slice[3] >> 3) & 7) | (8 if (rex & 4) else 0)
    return (
        code_slice[0] == 0x65
        and rex in (0x48, 0x4C)
        and code_slice[2] == 0x8B
        and (code_slice[3] & 0xC7) == 0x04
        and code_slice[4:9] == b'\x25\x58\x00\x00\x00'
        and reg != 4
    )


def parse_pe_full(data: bytes):
    pe = struct.unpack_from('<I', data, 0x3C)[0]
    nsec = struct.unpack_from('<H', data, pe + 6)[0]
    opt_sz = struct.unpack_from('<H', data, pe + 20)[0]
    opt = pe + 24
    sec_align, file_align = struct.unpack_from('<II', data, opt + 32)
    sz_img, sz_hdr = struct.unpack_from('<II', data, opt + 56)
    sec_at = opt + opt_sz
    sections = []
    for i in range(nsec):
        at = sec_at + i * 40
        name = data[at:at + 8].rstrip(b'\0').decode('ascii', 'replace')
        vsize, va, rsize, roff = struct.unpack_from('<IIII', data, at + 8)
        flags = struct.unpack_from('<I', data, at + 36)[0]
        sections.append((name, va, vsize, roff, rsize, flags))

    exc_rva, exc_size = struct.unpack_from('<II', data, opt + 112 + 8 * 3)
    funcs = []
    if exc_rva and exc_size:
        for _, va, vsize, roff, rsize, _ in sections:
            if va <= exc_rva < va + min(vsize, rsize):
                off = roff + (exc_rva - va)
                funcs = list(struct.iter_unpack('<III', data[off:off + exc_size]))
                break
    return {
        'pe': pe,
        'nsec': nsec,
        'opt': opt,
        'opt_sz': opt_sz,
        'sec_at': sec_at,
        'sec_align': sec_align,
        'file_align': file_align,
        'sz_img': sz_img,
        'sz_hdr': sz_hdr,
        'sections': sections,
        'funcs': funcs,
    }


def gi_ultra_repair(b: bytearray, info: dict, blake3_hex: str) -> None:
    """Match apps/larp/src/gi_ultra.rs: use Medium ranges for Ultra's three zero ranges."""
    if not blake3_hex.startswith('b99f876b74d4a77f'):
        return
    table_rva, size = 0x06b4d760, 0x400
    for _, va, vsize, roff, rsize, _ in info['sections']:
        if va <= table_rva and table_rva + size <= va + min(vsize, rsize):
            at = roff + (table_rva - va)
            break
    else:
        return
    table = bytes(b[at:at + size])
    row = 0x100
    ranges = (0x80, 0x90, 0xa0)
    shipped = (
        (0.5, 1.0, 0.5, 0.5),
        (0.75, 1.0, 0.75, 0.75),
        (0.0, 0.25, 0.0, 0.0),
        (1.0, 1.0, 1.0, 1.0),
    )
    for r, expected in enumerate(shipped):
        for rg in ranges:
            for w, value in enumerate(expected):
                p = r * row + rg + w * 4
                if table[p:p + 4] != struct.pack('<f', value):
                    return
    for rg in ranges:
        src = row + rg
        b[at + 3 * row + rg:at + 3 * row + rg + 16] = table[src:src + 16]


def prepare_pe_in_python(orig: bytes, blake3_hex: str = '') -> bytes:
    b = bytearray(orig)
    info = parse_pe_full(orig)
    pe, opt, sections = info['pe'], info['opt'], info['sections']

    def rva_to_off(rva: int):
        for _, va, vsize, roff, rsize, _ in sections:
            if va <= rva < va + min(vsize, rsize):
                return roff + (rva - va)
        return None

    chars = struct.unpack_from('<H', b, pe + 22)[0] | 0x2000
    struct.pack_into('<H', b, pe + 22, chars)
    struct.pack_into('<I', b, opt + 16, 0)
    struct.pack_into('<I', b, opt + 64, 0)
    dll_chars = struct.unpack_from('<H', b, opt + 70)[0] & ~0x0080
    struct.pack_into('<H', b, opt + 70, dll_chars)
    imp_dd = opt + 112 + 8 * 1
    imp_rva, _ = struct.unpack_from('<II', b, imp_dd)
    if imp_rva != 0:
        off = rva_to_off(imp_rva)
        cnt = 0
        while struct.unpack_from('<5I', b, off + cnt * 20) != (0, 0, 0, 0, 0):
            cnt += 1
        struct.pack_into('<II', b, imp_dd, imp_rva + cnt * 20, 20)
    struct.pack_into('<II', b, opt + 112 + 8 * 11, 0, 0)
    # Match larp-loader's prepare(): clear the TLS callback pointer and make its
    # DIR64 base relocation a no-op, so the copy never runs title TLS callbacks.
    tls_rva, tls_size = struct.unpack_from('<II', b, opt + 112 + 8 * 9)
    if tls_rva and tls_size:
        tls_off = rva_to_off(tls_rva)
        if tls_off is not None and tls_off + 0x20 <= len(b):
            struct.pack_into('<Q', b, tls_off + 0x18, 0)
            reloc_rva, reloc_size = struct.unpack_from('<II', b, opt + 112 + 8 * 5)
            reloc_off = rva_to_off(reloc_rva) if reloc_rva and reloc_size else None
            if reloc_off is not None:
                at, end = reloc_off, min(len(b), reloc_off + reloc_size)
                while at + 8 <= end:
                    page, block = struct.unpack_from('<II', b, at)
                    if block < 8 or at + block > end:
                        break
                    for entry in range(at + 8, at + block, 2):
                        e = struct.unpack_from('<H', b, entry)[0]
                        if (e >> 12) == 10 and page + (e & 0xFFF) == tls_rva + 0x18:
                            struct.pack_into('<H', b, entry, 0)
                    at += block
    gi_ultra_repair(b, info, blake3_hex)
    return bytes(b)


def discover_jump_tables_and_chunks(data: bytes, info: dict):
    exec_secs = [(n, va, min(vsize, rsize), roff) for n, va, vsize, roff, rsize, fl in info['sections'] if fl & 0x20000000]
    assert len(exec_secs) == 1, f'Expected 1 exec section, got {exec_secs}'
    _, va, sz, roff = exec_secs[0]
    sections = info['sections']

    def get_prolog_end(s: int, uinfo_rva: int) -> int:
        for _, sva, svsz, sroff, srsz, _ in sections:
            if sva <= uinfo_rva < sva + min(svsz, srsz):
                return s + data[sroff + (uinfo_rva - sva) + 1]
        return s

    pdata_map = {}
    for s, e, uinfo in info['funcs']:
        if s < e and va <= s and e <= va + sz:
            pe_end = get_prolog_end(s, uinfo)
            if (s, e) not in pdata_map or pe_end > pdata_map[(s, e)]:
                pdata_map[(s, e)] = pe_end

    ivs = sorted(pdata_map.keys())
    chunks = []
    cur = va
    prev_s = va
    for s, e in ivs:
        if s > cur:
            chunks.append((cur, s, cur, False, prev_s))
        chunks.append((s, e, pdata_map[(s, e)], True, s))
        if e > cur:
            prev_s, cur = s, e
    if cur < va + sz:
        chunks.append((cur, va + sz, cur, False, prev_s))
    return va, sz, roff, chunks


def clone_insn_clean(ins: Instruction) -> Instruction:
    be = BlockEncoder(64)
    be.add(ins)
    raw = be.encode(ins.ip)
    dec = next(iter(Decoder(64, raw, ip=ins.ip)))
    dec.ip = 0
    return dec


def decode_cfg_plus_eh(raw: bytes, s: int, e: int, full_text: bytes, text_va: int):
    if s >= e or not raw:
        return [], [], set()
    text_end = text_va + len(full_text)
    jtab_ranges = []

    def mark_jtab_from(ins_window):
        tgts = set()
        for prev in ins_window[-10:]:
            for opi in range(prev.op_count):
                if prev.op_kind(opi) == OpKind.MEMORY:
                    disp = prev.memory_displacement
                    scale = prev.memory_index_scale
                    if text_va <= disp < text_end and scale == 4:
                        off = disp - text_va
                        t_start = disp
                        while off + 4 <= len(full_text):
                            w = struct.unpack_from('<I', full_text, off)[0]
                            if text_va <= w < text_end:
                                tgts.add(w)
                                off += 4
                            else:
                                break
                        t_end = text_va + off
                        if t_end > t_start and t_start < e and t_end > s:
                            jtab_ranges.append((max(s, t_start), min(e, t_end)))
                    elif s <= disp < e and scale == 1 and prev.mnemonic == Mnemonic.MOVZX:
                        jtab_ranges.append((disp, e))
        return tgts

    def in_jtab(addr: int) -> bool:
        for js, je in jtab_ranges:
            if js <= addr < je:
                return True
        return False

    pos = 0
    n = e - s
    all_switch_tgts = set()
    work = []
    while pos < n and raw[pos] in (0xCC, 0x90):
        pos += 1
    if pos < n:
        work.append(s + pos)

    visited = set()
    while work:
        ip = work.pop()
        if ip in visited or not (s <= ip < e) or in_jtab(ip):
            continue
        dec = Decoder(64, raw[ip - s:], ip=ip)
        win = []
        while dec.can_decode and dec.ip not in visited and not in_jtab(dec.ip):
            cur_ip = dec.ip
            if raw[cur_ip - s] == 0xCC:
                break
            visited.add(cur_ip)
            ins = dec.decode()
            if ins.is_invalid or ins.is_privileged:
                break
            win.append(ins)
            fc = ins.flow_control
            if fc in (FlowControl.NEXT, FlowControl.CALL, FlowControl.INDIRECT_CALL):
                continue
            elif fc == FlowControl.CONDITIONAL_BRANCH:
                t = ins.near_branch_target
                if s <= t < e:
                    work.append(t)
                continue
            elif fc == FlowControl.UNCONDITIONAL_BRANCH:
                t = ins.near_branch_target
                if s <= t < e:
                    work.append(t)
                break
            elif fc == FlowControl.INDIRECT_BRANCH:
                st = mark_jtab_from(win)
                all_switch_tgts.update(st)
                for t in st:
                    if s <= t < e:
                        work.append(t)
                break
            else:
                break

    excluded = sorted(jtab_ranges)
    segments = []
    cur_p = s
    for js, je in excluded:
        js_c = min(e, max(s, js))
        je_c = min(e, max(s, je))
        if js_c > cur_p:
            segments.append((cur_p, js_c))
        scan = je_c
        while scan < e and scan not in visited and raw[scan - s] != 0xCC:
            scan += 1
        cur_p = max(cur_p, scan)
    if cur_p < e:
        segments.append((cur_p, e))

    sub_funcs = []
    cc_runs = []
    for seg_s, seg_e in segments:
        p = seg_s - s
        lim = seg_e - s
        while p < lim:
            if raw[p] == 0xCC:
                c0 = p
                while p < lim and raw[p] == 0xCC:
                    p += 1
                cc_runs.append((s + c0, p - c0))
                continue
            dec = Decoder(64, raw[p:lim], ip=s + p)
            ins_list = []
            valid = True
            while dec.can_decode:
                if raw[p + dec.position] == 0xCC:
                    break
                ins = dec.decode()
                if ins.is_invalid or ins.is_privileged:
                    valid = False
                    break
                ins_list.append(ins)
            if valid and ins_list:
                sub_funcs.append(ins_list)
                p += dec.position
            else:
                nxt_cc = raw.find(b'\xcc', p, lim)
                p = lim if nxt_cc == -1 else nxt_cc

    return sub_funcs, cc_runs, all_switch_tgts


def build_seq_from_recipe(recipe, full_text: bytes, va: int):
    """Rebuilds exact Instruction sequence from pickleable recipe `(mode, item_rvas_and_lens)`."""
    ivb_lower.SCRATCH_BASE = 0x1580
    mode, items, next_ip = recipe
    lbl = 1 << 60
    t_seq = []
    entry2_lbl = 0
    for idx_i, (ins_rva, ins_len, is_entry2) in enumerate(items):
        ins = next(iter(Decoder(64, full_text[ins_rva - va:ins_rva - va + ins_len], ip=ins_rva)))
        if not ivb_lower.is_ivb_supported(ins):
            part, lbl = ivb_lower.lower_single(ins, lbl)
        else:
            part = [clone_insn_clean(ins)]
        if is_entry2:
            entry2_lbl = lbl
            lbl += 1
            part[0].ip = entry2_lbl
        t_seq.extend(part)
    if next_ip != 0:
        t_seq.append(Instruction.create_branch(Code.JMP_REL32_64, next_ip))
    return t_seq, entry2_lbl


def pass1_worker(args):
    path_str, va, sz, roff, ivb_va_est, batch_chunks = args
    ivb_lower.SCRATCH_BASE = 0x1580
    data = Path(path_str).read_bytes()
    full_text = data[roff:roff + sz]

    inplace_edits = []
    # Pickleable specs: (kind, patch_rva, patch_len, recipe, retargets, cave_rva, aligned_tramp_size)
    tramp_specs = []
    unhandled_short = []
    stats = collections.Counter()

    for cs, ce, prolog_end, is_pdata, prev_s in batch_chunks:
        raw = full_text[cs - va:ce - va]
        start_off = 0
        if not is_pdata:
            k = 0
            while k < len(raw) and raw[k] in (0xCC, 0x90):
                k += 1
            jt = 0
            while k + 4 <= len(raw):
                w = struct.unpack_from('<I', raw, k)[0]
                if prev_s <= w < cs:
                    jt += 1
                    k += 4
                else:
                    break
            if jt > 0:
                while k < len(raw) and raw[k] == 0x00:
                    k += 1
                start_off = k

        sub_funcs, cc_runs, sw_tgts = decode_cfg_plus_eh(raw[start_off:], cs + start_off, ce, full_text, va)
        avail_caves = [[rva, length] for rva, length in cc_runs if length >= 5]

        for insns in sub_funcs:
            branch_targets = {prolog_end} | sw_tgts
            for ins in insns:
                if ins.flow_control in (FlowControl.CONDITIONAL_BRANCH, FlowControl.UNCONDITIONAL_BRANCH):
                    if ins.near_branch_target:
                        branch_targets.add(ins.near_branch_target)

            n = len(insns)
            state = [None] * n

            def measure_recipe(recipe) -> int:
                t_seq, _ = build_seq_from_recipe(recipe, full_text, va)
                be = BlockEncoder(64)
                be.add_many(t_seq)
                return align_up(len(be.encode(ivb_va_est)), 16)

            idx = 0
            while idx < n:
                ins = insns[idx]
                if state[idx] is not None or ivb_lower.is_ivb_supported(ins):
                    idx += 1
                    continue

                seq, _ = ivb_lower.lower_single(ins)
                be = BlockEncoder(64)
                be.add_many(seq)
                enc_here = be.encode(ins.ip)

                if len(enc_here) <= ins.len:
                    patched = enc_here + make_nops(ins.len - len(enc_here))
                    state[idx] = ('INPLACE', ins.ip, ins.len, patched)
                    stats['inplace'] += 1
                    idx += 1
                    continue

                if ins.len >= 5:
                    recipe = ('SINGLE', [(ins.ip, ins.len, False)], ins.next_ip)
                    tsz = measure_recipe(recipe)
                    state[idx] = ('TRAMP', ins.ip, ins.len)
                    tramp_specs.append(('SINGLE', ins.ip, ins.len, recipe, [], 0, tsz))
                    stats['tramp_5b'] += 1
                    idx += 1
                    continue

                # 3a: Pair Forward
                if idx + 1 < n:
                    nxt = insns[idx + 1]
                    nxt_raw = full_text[nxt.ip - va:nxt.ip - va + 9]
                    if (
                        ins.flow_control == FlowControl.NEXT
                        and ins.ip >= prolog_end
                        and nxt.ip not in branch_targets
                        and nxt.flow_control not in (FlowControl.CALL, FlowControl.INDIRECT_CALL)
                        and not is_static_tls_load(nxt_raw)
                        and (ins.len + nxt.len) >= 5
                    ):
                        tail_ip = nxt.next_ip if nxt.flow_control in (FlowControl.NEXT, FlowControl.CONDITIONAL_BRANCH) else 0
                        recipe = ('SINGLE', [(ins.ip, ins.len, False), (nxt.ip, nxt.len, False)], tail_ip)
                        tsz = measure_recipe(recipe)
                        tot_len = ins.len + nxt.len
                        state[idx] = ('TRAMP', ins.ip, tot_len)
                        state[idx + 1] = ('CONSUMED',)
                        tramp_specs.append(('SINGLE', ins.ip, tot_len, recipe, [], 0, tsz))
                        stats['pair_fwd'] += 1
                        idx += 2
                        continue

                # 3b: Pair Backward (including merging into an immediately preceding SINGLE TRAMP!)
                if idx > 0:
                    prv = insns[idx - 1]
                    prv_st = state[idx - 1]
                    prv_raw = full_text[prv.ip - va:prv.ip - va + 9]
                    if (
                        prv_st is not None
                        and prv_st[0] == 'TRAMP'
                        and tramp_specs
                        and tramp_specs[-1][0] == 'SINGLE'
                        and tramp_specs[-1][1] + tramp_specs[-1][2] == ins.ip
                        and prv.flow_control == FlowControl.NEXT
                        and ins.ip not in branch_targets
                    ):
                        old_kind, old_rva, old_len, (_, old_items, _), old_ret, old_cave, _ = tramp_specs[-1]
                        new_recipe = ('SINGLE', old_items + [(ins.ip, ins.len, False)], ins.next_ip)
                        new_tsz = measure_recipe(new_recipe)
                        new_len = old_len + ins.len
                        tramp_specs[-1] = (old_kind, old_rva, new_len, new_recipe, old_ret, old_cave, new_tsz)
                        state[idx - 1] = ('TRAMP', old_rva, new_len)
                        state[idx] = ('CONSUMED',)
                        stats['merge_prev_tramp'] += 1
                        idx += 1
                        continue
                    can_use_prv = (prv_st is None) or (prv_st[0] == 'INPLACE')
                    if (
                        can_use_prv
                        and prv.flow_control in (FlowControl.NEXT, FlowControl.CONDITIONAL_BRANCH)
                        and prv.ip >= prolog_end
                        and ins.ip not in branch_targets
                        and not is_static_tls_load(prv_raw)
                        and (prv.len + ins.len) >= 5
                    ):
                        if prv_st is not None and prv_st[0] == 'INPLACE':
                            stats['inplace'] -= 1
                        recipe = ('SINGLE', [(prv.ip, prv.len, False), (ins.ip, ins.len, False)], ins.next_ip)
                        tsz = measure_recipe(recipe)
                        tot_len = prv.len + ins.len
                        state[idx - 1] = ('TRAMP', prv.ip, tot_len)
                        state[idx] = ('CONSUMED',)
                        tramp_specs.append(('SINGLE', prv.ip, tot_len, recipe, [], 0, tsz))
                        stats['pair_bwd'] += 1
                        idx += 1
                        continue

                # 3c: 5B 0xCC cave within rel8
                cave_found = 0
                for c_item in avail_caves:
                    c_rva, c_len = c_item
                    if c_len >= 5 and -128 <= (c_rva - (ins.ip + 2)) <= 127:
                        cave_found = c_rva
                        c_item[0] += 5
                        c_item[1] -= 5
                        break
                if cave_found:
                    recipe = ('CAVE', [(ins.ip, ins.len, False)], ins.next_ip)
                    tsz = measure_recipe(recipe)
                    state[idx] = ('CAVE', ins.ip, ins.len, cave_found)
                    tramp_specs.append(('CAVE', ins.ip, ins.len, recipe, [], cave_found, tsz))
                    stats['cave_rel8'] += 1
                    idx += 1
                    continue

                # 3d: Dual-entry 3-instruction block
                if idx + 2 < n:
                    nxt = insns[idx + 1]
                    nxt2 = insns[idx + 2]
                    tot3 = ins.len + nxt.len + nxt2.len
                    nxt_raw = full_text[nxt.ip - va:nxt.ip - va + 9]
                    nxt2_raw = full_text[nxt2.ip - va:nxt2.ip - va + 9]
                    retargets = []
                    retarget_ok = True
                    new_tgt = ins.ip + 5
                    for b_ins in insns:
                        if b_ins.flow_control in (FlowControl.CONDITIONAL_BRANCH, FlowControl.UNCONDITIONAL_BRANCH) and b_ins.near_branch_target == nxt.ip:
                            if ins.ip <= b_ins.ip < nxt2.next_ip:
                                retarget_ok = False
                                break
                            if b_ins.len == 2:
                                disp8 = new_tgt - (b_ins.ip + 2)
                                if not (-128 <= disp8 <= 127):
                                    retarget_ok = False
                                    break
                                retargets.append((b_ins.ip, 2, bytes([data[roff + (b_ins.ip - va)], disp8 & 0xFF])))
                            elif b_ins.len in (5, 6):
                                hdr_len = b_ins.len - 4
                                disp32 = new_tgt - (b_ins.ip + b_ins.len)
                                hdr = data[roff + (b_ins.ip - va):roff + (b_ins.ip - va) + hdr_len]
                                retargets.append((b_ins.ip, b_ins.len, hdr + struct.pack('<i', disp32)))
                            else:
                                retarget_ok = False
                                break
                    if (
                        retarget_ok
                        and tot3 >= 10
                        and ins.ip >= prolog_end
                        and nxt2.ip not in branch_targets
                        and nxt.flow_control == FlowControl.NEXT
                        and nxt2.flow_control not in (FlowControl.CALL, FlowControl.INDIRECT_CALL)
                        and not is_static_tls_load(nxt_raw)
                        and not is_static_tls_load(nxt2_raw)
                    ):
                        tail_ip = nxt2.next_ip if nxt2.flow_control in (FlowControl.NEXT, FlowControl.CONDITIONAL_BRANCH) else 0
                        recipe = ('DUAL', [(ins.ip, ins.len, False), (nxt.ip, nxt.len, True), (nxt2.ip, nxt2.len, False)], tail_ip)
                        tsz = measure_recipe(recipe)
                        state[idx] = ('DUAL', ins.ip, tot3)
                        state[idx + 1] = ('CONSUMED',)
                        state[idx + 2] = ('CONSUMED',)
                        tramp_specs.append(('DUAL', ins.ip, tot3, recipe, retargets, 0, tsz))
                        stats['dual_tramp'] += 1
                        idx += 3
                        continue

                unhandled_short.append((hex(ins.ip), ins.len, str(ins)))
                idx += 1

            for st in state:
                if st is not None and st[0] == 'INPLACE':
                    inplace_edits.append((st[1], st[2], st[3]))

    return inplace_edits, tramp_specs, unhandled_short, stats


def pass2_encode_worker(args):
    path_str, va, sz, roff, base_ivb_rva, tramp_specs = args
    ivb_lower.SCRATCH_BASE = 0x1580
    data = Path(path_str).read_bytes()
    full_text = data[roff:roff + sz]

    ivb_sub = bytearray()
    text_patches = []  # (rva, bytes)
    cur_rva = base_ivb_rva

    for kind, patch_rva, patch_len, recipe, retargets, cave_rva, expected_tsz in tramp_specs:
        t_seq, entry2_lbl = build_seq_from_recipe(recipe, full_text, va)
        be = BlockEncoder(64)
        be.add_many(t_seq)
        mc = be.encode(cur_rva)
        padded_len = align_up(len(mc), 16)
        assert padded_len == expected_tsz, f'Trampoline size changed: {padded_len} != {expected_tsz} at {hex(patch_rva)}'
        ivb_sub.extend(mc)
        if padded_len > len(mc):
            ivb_sub.extend(b'\xcc' * (padded_len - len(mc)))

        if kind == 'SINGLE':
            rel32 = cur_rva - (patch_rva + 5)
            text_patches.append((patch_rva, b'\xe9' + struct.pack('<i', rel32) + make_nops(patch_len - 5)))
        elif kind == 'CAVE':
            rel32 = cur_rva - (cave_rva + 5)
            text_patches.append((cave_rva, b'\xe9' + struct.pack('<i', rel32)))
            disp8 = cave_rva - (patch_rva + 2)
            text_patches.append((patch_rva, bytes([0xEB, disp8 & 0xFF]) + make_nops(patch_len - 2)))
        elif kind == 'DUAL':
            split_idx = next(i for i, x in enumerate(t_seq) if x.ip == entry2_lbl)
            be_pre = BlockEncoder(64)
            be_pre.add_many(t_seq[:split_idx])
            entry2_rva = cur_rva + len(be_pre.encode(cur_rva))
            rel1 = cur_rva - (patch_rva + 5)
            rel2 = entry2_rva - (patch_rva + 10)
            text_patches.append((
                patch_rva,
                b'\xe9' + struct.pack('<i', rel1) + b'\xe9' + struct.pack('<i', rel2) + make_nops(patch_len - 10),
            ))
            for rt_rva, _, rt_bytes in retargets:
                text_patches.append((rt_rva, rt_bytes))

        cur_rva += padded_len

    return bytes(ivb_sub), text_patches


def recompile_one_pe(orig_path: Path, cache_images_dir: Path, prepared_dir: Path):
    t0 = time.time()
    import blake3
    blake3_hex = blake3.blake3(orig_path.read_bytes()).hexdigest()
    hash16 = blake3_hex[:16]

    prep_candidates = [
        prepared_dir / f'larp-image-{hash16}.dll',
        cache_images_dir / f'larp-image-{hash16}.dll',
        cache_images_dir / f'victory-image-{hash16}.dll',
    ]
    prep_path = next((p for p in prep_candidates if p.is_file()), None)
    ivb_path = cache_images_dir / f'victory-ivb-{hash16}.dll'

    if prep_path is not None:
        base_bytes = prep_path.read_bytes()
    else:
        base_bytes = prepare_pe_in_python(orig_path.read_bytes(), blake3_hex)

    info = parse_pe_full(base_bytes)
    va, sz, roff, chunks = discover_jump_tables_and_chunks(base_bytes, info)
    ivb_va = align_up(info['sz_img'], info['sec_align'])
    src_for_workers = prep_path if prep_path is not None else orig_path

    num_workers = 12 if len(chunks) > 2000 else 1
    # Contiguous chunk slices so trampolines stay ordered in .ivb!
    step = (len(chunks) + num_workers - 1) // num_workers
    batches = [chunks[i:i + step] for i in range(0, len(chunks), step)]

    worker_inplace = []
    worker_specs = []
    all_unhandled = []
    tot_stats = collections.Counter()

    if num_workers > 1:
        with cf.ProcessPoolExecutor(max_workers=num_workers) as ex:
            for inp, sp, unh, st in ex.map(pass1_worker, [(str(src_for_workers), va, sz, roff, ivb_va, b) for b in batches]):
                worker_inplace.extend(inp)
                worker_specs.append(sp)
                all_unhandled.extend(unh)
                tot_stats.update(st)
    else:
        inp, sp, unh, st = pass1_worker((str(src_for_workers), va, sz, roff, ivb_va, chunks))
        worker_inplace.extend(inp)
        worker_specs.append(sp)
        all_unhandled.extend(unh)
        tot_stats.update(st)

    assert not all_unhandled, f'Unhandled <5B sites in {orig_path.name}: {all_unhandled}'

    # Compute exact base_ivb_rva per batch and run Pass 2 across 12 cores!
    p2_args = []
    running_ivb_rva = ivb_va
    for sp in worker_specs:
        if sp:
            p2_args.append((str(src_for_workers), va, sz, roff, running_ivb_rva, sp))
            running_ivb_rva += sum(x[6] for x in sp)

    ivb_buf = bytearray()
    all_text_patches = []
    if len(p2_args) > 1:
        with cf.ProcessPoolExecutor(max_workers=min(12, len(p2_args))) as ex:
            for sub_ivb, tpatches in ex.map(pass2_encode_worker, p2_args):
                ivb_buf.extend(sub_ivb)
                all_text_patches.extend(tpatches)
    elif len(p2_args) == 1:
        sub_ivb, tpatches = pass2_encode_worker(p2_args[0])
        ivb_buf.extend(sub_ivb)
        all_text_patches.extend(tpatches)

    out_pe = bytearray(base_bytes)
    for rva, _, new_bytes in worker_inplace:
        off = roff + (rva - va)
        out_pe[off:off + len(new_bytes)] = new_bytes

    for rva, patch_bytes in all_text_patches:
        off = roff + (rva - va)
        out_pe[off:off + len(patch_bytes)] = patch_bytes

    if ivb_buf:
        sec_dd = info['opt'] + 112 + 8 * 4
        sec_off_dd, sec_sz_dd = struct.unpack_from('<II', out_pe, sec_dd)
        if sec_off_dd and sec_sz_dd:
            if sec_off_dd + sec_sz_dd == len(out_pe):
                del out_pe[sec_off_dd:]
            struct.pack_into('<II', out_pe, sec_dd, 0, 0)

        raw_ptr = align_up(len(out_pe), info['file_align'])
        if raw_ptr > len(out_pe):
            out_pe.extend(b'\x00' * (raw_ptr - len(out_pe)))

        ivb_vsize = len(ivb_buf)
        ivb_rsize = align_up(ivb_vsize, info['file_align'])
        out_pe.extend(ivb_buf)
        if ivb_rsize > ivb_vsize:
            out_pe.extend(b'\xcc' * (ivb_rsize - ivb_vsize))

        hdr_off = info['sec_at'] + info['nsec'] * 40
        assert hdr_off + 40 <= info['sz_hdr'], 'No room in PE section header table!'
        assert out_pe[hdr_off:hdr_off + 40] == b'\x00' * 40, 'Section header slot not zero!'
        sec_hdr = struct.pack(
            '<8sIIIIIIHHI',
            b'.ivb\x00\x00\x00\x00',
            ivb_vsize,
            ivb_va,
            ivb_rsize,
            raw_ptr,
            0, 0, 0, 0,
            0x60000020,
        )
        out_pe[hdr_off:hdr_off + 40] = sec_hdr
        struct.pack_into('<H', out_pe, info['pe'] + 6, info['nsec'] + 1)
        new_sz_img = align_up(ivb_va + ivb_vsize, info['sec_align'])
        struct.pack_into('<I', out_pe, info['opt'] + 56, new_sz_img)

    tmp_path = ivb_path.with_suffix('.tmp')
    tmp_path.write_bytes(out_pe)
    if ivb_path.exists():
        ivb_path.unlink()
    tmp_path.rename(ivb_path)

    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.LoadLibraryExW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32]
    k32.LoadLibraryExW.restype = ctypes.c_void_p
    k32.FreeLibrary.argtypes = [ctypes.c_void_p]
    k32.FreeLibrary.restype = ctypes.c_int

    hmod = k32.LoadLibraryExW(str(ivb_path), None, 0)
    err = ctypes.get_last_error()
    assert hmod, f'LoadLibraryExW FAILED on {ivb_path} with Win32 error {err}!'
    k32.FreeLibrary(hmod)

    dt = time.time() - t0
    print(
        f'[OK] {orig_path.name:32s} -> {ivb_path.name} | '
        f'.ivb={len(ivb_buf)/1048576:5.2f} MiB | stats={dict(tot_stats)} | LoadLibraryExW=OK ({dt:.1f}s)',
        flush=True,
    )


def main():
    ap = argparse.ArgumentParser(description='Generate AVX1 (Ivy Bridge) translated title images for PascalVODKA legacy CPU mode.')
    ap.add_argument('--game-dir', default=os.environ.get('GTA6_GAME_DIR', ''),
                    help='folder containing game_scarlett_master.exe and the Xbox title DLLs')
    ap.add_argument('--out-dir', default=os.environ.get('VODKA_IVB_OUT_DIR', ''),
                    help='output folder; use <install>\\cache\\images (or point LARP_IVB_DIR at it)')
    ap.add_argument('--prepared-dir', default=os.environ.get('VODKA_PREPARED_DIR', ''),
                    help='optional folder with larp-image-<hash16>.dll prepared by a previous run; '
                         'when absent the same preparation is done in Python')
    args = ap.parse_args()
    if not args.game_dir or not args.out_dir:
        ap.error('--game-dir and --out-dir are required (or set GTA6_GAME_DIR and VODKA_IVB_OUT_DIR)')
    game_dir = Path(args.game_dir).expanduser().resolve()
    cache_images_dir = Path(args.out_dir).expanduser().resolve()
    prepared_dir = Path(args.prepared_dir).expanduser().resolve() if args.prepared_dir else cache_images_dir
    if not (game_dir / 'game_scarlett_master.exe').is_file():
        ap.error(f'game_scarlett_master.exe not found in {game_dir}')
    cache_images_dir.mkdir(parents=True, exist_ok=True)

    targets = [
        'amd_fidelityfx_loader_xbox.dll',
        'amd_fidelityfx_upscaler_xbox.dll',
        'XboxBvhBuilder.dll',
        'Bink2Scarlett.dll',
        'libHttpClient.GDK.dll',
        'game_scarlett_master.exe',
    ]
    for name in targets:
        if (game_dir / name).is_file():
            recompile_one_pe(game_dir / name, cache_images_dir, prepared_dir)
        else:
            print(f'[skip] {name} not found in {game_dir}', flush=True)


if __name__ == '__main__':
    main()
