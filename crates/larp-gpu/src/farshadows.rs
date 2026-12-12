//! The sun's far shadow cascades redrawn one frame in N (from the GTX 1080
//! Ti fork, vp-fraps/pascalvodka-gtx1080ti). Off by default: nothing changes
//! unless the F10 menu's "Far shadows" line (Picture page) or
//! `LARP_SHADOW_FAR_EVERY` asks for it.
//!
//! - Off (the default): the far cascades are drawn as the environment says,
//!   every frame, without their mesh draws under `LARP_SKIP_SHADOW_MESH`
//!   (`crate::draw` `State::far_shadow_mesh`), as before.
//! - One frame in N (3 or 6, the two rhythms played): the two far
//!   cascades are drawn whole one frame in N, and left as they are in the
//!   frames between (their draws skipped, their part of the atlas not
//!   cleared, `crate::draw`). Their constants are frozen with the atlas in
//!   those frames (`crate::shadowfreeze`; `LARP_SHADOW_FAR_FREEZE=0` turns
//!   that off, and the far shadows then flicker when the camera turns).
//!   `LARP_SKIP_SHADOW_MESH` is not used while it is on: the far shadows are
//!   whole, only drawn less often.
//!
//! A change asked while the title runs takes effect from the frame after the
//! one being recorded: every decision about a frame (its atlas cleared whole
//! or not, its far draws made or left out, its readers' constants frozen or
//! not) is taken with the frame's own choice, so no frame mixes two (a list
//! of an earlier frame translated later by a thread of ours keeps the
//! earlier choice, `crate::draw::recorded_frame`). Each change of what is
//! done bumps a generation: what the atlas and the freeze knew under another
//! one (the atlas's turns, the drawings on the card, the readers' views met)
//! is dropped at the first frame of the new one, and the far cascades are
//! drawn at once.

use std::sync::atomic::{AtomicU64, Ordering};

/// `LARP_SHADOW_FAR_EVERY`: the far cascades drawn one frame in `every`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct FarEvery {
    /// One frame in this many (one of [`RHYTHMS`]).
    pub(crate) every: u64,
    /// The near cascades, drawn every frame: the cells before this one.
    pub(crate) keep: u32,
}

/// What is done to the far cascades in a frame.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct Config {
    /// Drawn one frame in N (`LARP_SHADOW_FAR_EVERY`, or the menu).
    pub(crate) every: Option<FarEvery>,
    /// Mesh draws kept in the cells before this one only
    /// (`LARP_SKIP_SHADOW_MESH`; without `every` only).
    pub(crate) mesh_keep: Option<u32>,
    /// The readers' constants frozen with the atlas from this cascade on
    /// (with `every` only, unless `LARP_SHADOW_FAR_FREEZE=0`).
    pub(crate) freeze: Option<usize>,
}

/// Nothing done: the title's far cascades drawn every frame.
pub(crate) const OFF: Config = Config { every: None, mesh_keep: None, freeze: None };

/// The cascades of the sun's atlas.
const CASCADES: u32 = 4;

/// The rhythms offered, by the menu (F10, Picture page) and by
/// `LARP_SHADOW_FAR_EVERY` alike: the two that were played on a GTX 1080 Ti
/// (in 1 in 6 the far shadows already advance in small steps when driving).
pub const RHYTHMS: [u32; 2] = [3, 6];

/// The near cascades drawn every frame with a rhythm of the menu's.
const NEAR: u32 = 2;

/// The menu's "off": the environment's variables decide.
const ENVIRONMENT: u64 = 0;

/// `LARP_SHADOW_FAR_EVERY`'s value: unset, `0`, `1` or `off` for none; `N`
/// (3 or 6) for the cascades after the first two drawn one frame in N;
/// `N,keep=K` (or `N,K`) for those after the first K.
pub fn parse_far_every_value(raw: &str) -> Result<Option<u32>, ()> {
    parse_far_every(raw).map(|far| far.map(|far| far.every as u32))
}

/// Whether `every` is one of [`RHYTHMS`].
fn offered(every: u64) -> bool {
    RHYTHMS.iter().any(|&n| u64::from(n) == every)
}

pub(crate) fn parse_far_every(raw: &str) -> Result<Option<FarEvery>, ()> {
    let v = raw.trim().to_ascii_lowercase();
    if matches!(v.as_str(), "" | "0" | "1" | "off" | "false" | "none") {
        return Ok(None);
    }
    let (n, keep) = match v.split_once(',') {
        Some((n, k)) => (n.trim(), Some(k.trim())),
        None => (v.as_str(), None),
    };
    let every: u64 = n.parse().map_err(|_| ())?;
    if !offered(every) {
        return Err(());
    }
    let keep = match keep {
        None => NEAR,
        Some(k) => k.strip_prefix("keep=").or_else(|| k.strip_prefix("near=")).unwrap_or(k).trim().parse().map_err(|_| ())?,
    };
    Ok(Some(FarEvery { every, keep }))
}

/// `LARP_SKIP_SHADOW_MESH`'s value: the cascades whose mesh draws are kept
/// (the nearest ones), `None` for all of them (unset, `0`, `off`). `far`
/// (or `1`, `on`) keeps two, `keep=N` keeps N, `all` none.
pub(crate) fn parse_mesh_keep(raw: &str) -> Result<Option<u32>, ()> {
    let v = raw.trim().to_ascii_lowercase();
    match v.as_str() {
        "" | "0" | "off" | "false" | "none" => Ok(None),
        "1" | "on" | "true" | "far" | "near" | "smart" => Ok(Some(2)),
        "all" => Ok(Some(0)),
        _ => v.strip_prefix("keep=").or_else(|| v.strip_prefix("near=")).and_then(|n| n.parse().ok()).map(Some).ok_or(()),
    }
}

/// `LARP_SHADOW_FAR_FREEZE`'s value: on (unset too) or off.
fn parse_freeze(raw: &str) -> Result<bool, ()> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "0" | "off" | "false" | "none" => Ok(false),
        "" | "1" | "on" | "true" => Ok(true),
        _ => Err(()),
    }
}

/// The freeze's first cascade with `every`, if it can be on.
fn freeze_with(every: Option<FarEvery>) -> Option<usize> {
    every.map(|far| far.keep).filter(|keep| (1..CASCADES).contains(keep)).map(|keep| keep as usize)
}

/// What the environment's variables ask for, and whether the freeze goes
/// with a rhythm (`LARP_SHADOW_FAR_FREEZE`, on unless `0`): read once, said
/// in the log.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Environment {
    config: Config,
    freeze: bool,
}

fn environment() -> Environment {
    static ENV: std::sync::OnceLock<Environment> = std::sync::OnceLock::new();
    *ENV.get_or_init(|| {
        let var = |name: &str| std::env::var(name).ok();
        let mesh_keep = var("LARP_SKIP_SHADOW_MESH").and_then(|raw| match parse_mesh_keep(&raw) {
            Ok(keep) => keep,
            Err(()) => {
                tracing::warn!(value = raw, "LARP_SKIP_SHADOW_MESH: not a value (off, far, all, keep=N), ignored");
                None
            }
        });
        let every = var("LARP_SHADOW_FAR_EVERY").and_then(|raw| match parse_far_every(&raw) {
            Ok(far) => far,
            Err(()) => {
                tracing::warn!(value = raw, "LARP_SHADOW_FAR_EVERY: not a value (off, 3, 6, N,keep=K), ignored");
                None
            }
        });
        let freeze = var("LARP_SHADOW_FAR_FREEZE").is_none_or(|raw| {
            parse_freeze(&raw).unwrap_or_else(|()| {
                tracing::warn!(value = raw, "LARP_SHADOW_FAR_FREEZE: not a value (1 or 0), it stays on");
                true
            })
        });
        let config = with_rhythm(every, mesh_keep, freeze);
        match (config.every, mesh_keep) {
            (Some(_), Some(_)) => tracing::info!(
                "shadows: far cascades {} (LARP_SHADOW_FAR_EVERY; LARP_SKIP_SHADOW_MESH is not used with it)",
                name(config)
            ),
            (Some(_), None) => tracing::info!("shadows: far cascades {} (LARP_SHADOW_FAR_EVERY)", name(config)),
            (None, Some(keep)) => {
                tracing::info!(keep, "shadows: the sun's far cascades left out for mesh draws (LARP_SKIP_SHADOW_MESH)")
            }
            (None, None) => {}
        }
        Environment { config, freeze }
    })
}

/// The config of a rhythm (`None`: the environment's mesh draws left out,
/// if any): the rhythm wins over `LARP_SKIP_SHADOW_MESH`.
fn with_rhythm(every: Option<FarEvery>, mesh_keep: Option<u32>, freeze: bool) -> Config {
    match every {
        Some(_) => Config { every, mesh_keep: None, freeze: if freeze { freeze_with(every) } else { None } },
        None => Config { every: None, mesh_keep, freeze: None },
    }
}

/// The config of a mode (`ENVIRONMENT`, or a rhythm of [`RHYTHMS`]), `env`
/// being the environment's. A rhythm the environment asks for keeps its
/// near cascades (`N,keep=K`).
fn config_of(mode: u64, env: Environment) -> Config {
    match mode {
        mode if offered(mode) => {
            let far = match env.config.every {
                Some(far) if far.every == mode => far,
                _ => FarEvery { every: mode, keep: NEAR },
            };
            with_rhythm(Some(far), None, env.freeze)
        }
        _ => env.config,
    }
}

/// The choice as it stands: the mode asked (`now`, a rhythm or
/// [`ENVIRONMENT`]), the one before it (`was`), the frames from which `now`
/// holds (`from`; earlier ones keep `was`), and the generation of `now`'s
/// config (bumped when a change changes what is done).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Switch {
    now: u64,
    was: u64,
    generation: u64,
    from: u64,
}

impl Switch {
    const START: Switch = Switch { now: ENVIRONMENT, was: ENVIRONMENT, generation: 0, from: 0 };

    /// In one word: `now` bits 0..4, `was` 4..8, `generation` 8..32, `from` 32..64.
    const fn pack(self) -> u64 {
        (self.now & 0xF) | (self.was & 0xF) << 4 | (self.generation & 0xFF_FFFF) << 8 | self.from << 32
    }

    const fn unpack(w: u64) -> Switch {
        Switch { now: w & 0xF, was: w >> 4 & 0xF, generation: w >> 8 & 0xFF_FFFF, from: w >> 32 }
    }

    /// The mode and the generation of `frame`.
    fn at(self, frame: u64, env: Environment) -> (u64, u64) {
        if frame >= self.from || self.was == self.now {
            (self.now, self.generation)
        } else if config_of(self.was, env) == config_of(self.now, env) {
            (self.was, self.generation)
        } else {
            (self.was, self.generation.saturating_sub(1))
        }
    }

    /// Once `frame` is [`SETTLED`] frames past the change, no list of a
    /// frame before it is still to come (lists of two frames at most are
    /// translated at once): the change is over, `was` is `now`.
    fn settled(self, frame: u64) -> Option<Switch> {
        (self.was != self.now && frame >= self.from.saturating_add(SETTLED)).then_some(Switch { was: self.now, ..self })
    }

    /// `mode` asked while `frame` is being recorded: from the next frame on.
    /// The frames before keep the mode they have (a change asked again
    /// before the last one took effect replaces it).
    fn asked(self, mode: u64, frame: u64, env: Environment) -> Switch {
        let (was, generation) = self.at(frame, env);
        let generation = if config_of(mode, env) == config_of(was, env) { generation } else { generation + 1 };
        Switch { now: mode, was, generation, from: (frame + 1).min(u64::from(u32::MAX)) }
    }
}

static SWITCH: AtomicU64 = AtomicU64::new(Switch::START.pack());

/// Frames after a change before it is over ([`Switch::settled`]); as many
/// as the atlas keeps its decisions for (`crate::draw` `DECIDED`).
const SETTLED: u64 = 8;

/// What is done to the far cascades in `frame`, and its generation.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct Now {
    pub(crate) config: Config,
    pub(crate) generation: u64,
}

/// What is done to the far cascades in the frame `frame` gives
/// (`crate::draw::recorded_frame`), asked only while a change is under way
/// (this is asked at every constant view a bind walks).
pub(crate) fn at(frame: impl FnOnce() -> u64) -> Now {
    let env = environment();
    let s = Switch::unpack(SWITCH.load(Ordering::Acquire));
    let (mode, generation) = if s.was == s.now {
        (s.now, s.generation)
    } else {
        let frame = frame();
        if let Some(settled) = s.settled(frame) {
            // Later asks take the quick way again (a failed exchange: a
            // change asked meanwhile, settled later).
            let _ = SWITCH.compare_exchange(s.pack(), settled.pack(), Ordering::AcqRel, Ordering::Relaxed);
        }
        s.at(frame, env)
    };
    Now { config: config_of(mode, env), generation }
}

/// Whether anything is done to the far cascades in a frame now or in the
/// frames still under the choice before (draws then look at their target's
/// size).
pub(crate) fn touched() -> bool {
    let env = environment();
    let s = Switch::unpack(SWITCH.load(Ordering::Acquire));
    config_of(s.now, env) != OFF || config_of(s.was, env) != OFF
}

/// The far cascades drawn one frame in `rhythm` (3 or 6), or as the
/// environment says (`None`, or any other number), from the frame after
/// the one being recorded. The settings (`larp_hle::settings`) ask at the
/// start and at each change in the F10 menu.
pub fn ask(rhythm: Option<u32>) {
    let mode = rhythm.map(u64::from).filter(|&n| offered(n)).unwrap_or(ENVIRONMENT);
    let env = environment();
    let frame = crate::draw::frame_now();
    let mut said = Switch::START;
    let mut before = Switch::START;
    let _ = SWITCH.fetch_update(Ordering::AcqRel, Ordering::Acquire, |w| {
        before = Switch::unpack(w);
        said = before.asked(mode, frame, env);
        Some(said.pack())
    });
    if said.generation != before.generation || said.now != before.now {
        tracing::info!(
            "shadows: far shadows {} from frame {} (generation {})",
            name(config_of(mode, env)),
            said.from,
            said.generation
        );
    }
}

/// A config's name for the log and the menu.
fn name(config: Config) -> String {
    match (config.every, config.mesh_keep) {
        (Some(far), _) => format!(
            "one frame in {} (the first {} cascades every frame), {}",
            far.every,
            far.keep,
            if config.freeze.is_some() { "frozen in between" } else { "not frozen (LARP_SHADOW_FAR_FREEZE=0)" }
        ),
        (None, Some(keep)) => format!("every frame, no mesh draws past cascade {keep} (LARP_SKIP_SHADOW_MESH)"),
        (None, None) => "every frame".to_owned(),
    }
}

/// The menu's line: what the far cascades get now.
pub fn status() -> String {
    format!("Far cascades now: {}.", name(at(crate::draw::frame_now).config))
}

#[cfg(test)]
mod tests {
    use super::*;

    const NONE: Environment = Environment { config: OFF, freeze: true };
    /// `LARP_SKIP_SHADOW_MESH=far`, as `Run-Pascal.cmd` has it.
    const SKIP: Environment = Environment { config: Config { every: None, mesh_keep: Some(2), freeze: None }, freeze: true };
    const EVERY3: Config = Config { every: Some(FarEvery { every: 3, keep: 2 }), mesh_keep: None, freeze: Some(2) };

    #[test]
    fn the_variables_values() {
        assert_eq!(parse_mesh_keep("far"), Ok(Some(2)));
        assert_eq!(parse_mesh_keep("keep=3"), Ok(Some(3)));
        assert_eq!(parse_mesh_keep("all"), Ok(Some(0)));
        assert_eq!(parse_mesh_keep("x"), Err(()));
        assert_eq!(parse_freeze(""), Ok(true));
        assert_eq!(parse_freeze("0"), Ok(false));
        assert_eq!(parse_freeze("2"), Err(()));
        assert_eq!(parse_far_every_value("3,keep=1"), Ok(Some(3)));
        assert_eq!(parse_far_every_value("off"), Ok(None));
        // Only the rhythms offered: 3 and 6.
        assert_eq!(parse_far_every_value("6"), Ok(Some(6)));
        for not_offered in ["2", "4", "5", "8"] {
            assert_eq!(parse_far_every_value(not_offered), Err(()), "{not_offered}");
        }
        // A freeze with every near cascade kept has nothing to freeze.
        assert_eq!(freeze_with(Some(FarEvery { every: 3, keep: 4 })), None);
    }

    #[test]
    fn off_is_the_environments_and_a_rhythm_wins_over_the_mesh_skip() {
        // Off: as the environment says (the launcher's LARP_SKIP_SHADOW_MESH).
        assert_eq!(config_of(ENVIRONMENT, SKIP), SKIP.config);
        assert_eq!(config_of(ENVIRONMENT, NONE), OFF);
        // A rhythm: the far cascades whole, one frame in N, frozen.
        assert_eq!(config_of(3, SKIP), EVERY3);
        for n in RHYTHMS {
            let c = config_of(u64::from(n), SKIP);
            assert_eq!((c.every.map(|f| f.every), c.mesh_keep, c.freeze), (Some(u64::from(n)), None, Some(2)), "{n}");
        }
        // LARP_SHADOW_FAR_FREEZE=0: the rhythm alone.
        let unfrozen = Environment { freeze: false, ..SKIP };
        assert_eq!(config_of(3, unfrozen).freeze, None);
        // The environment's rhythm keeps its near cascades.
        let env = Environment { config: with_rhythm(Some(FarEvery { every: 6, keep: 1 }), Some(2), true), freeze: true };
        assert_eq!(env.config.mesh_keep, None);
        assert_eq!(config_of(6, env).every, Some(FarEvery { every: 6, keep: 1 }));
        assert_eq!(config_of(3, env).every, Some(FarEvery { every: 3, keep: 2 }));
        // A rhythm that is not offered is the environment's.
        for n in [1, 2, 4, 5, 7, 8] {
            assert_eq!(config_of(n, SKIP), SKIP.config, "{n}");
        }
    }

    #[test]
    fn the_switch_fits_its_word() {
        let s = Switch { now: 6, was: ENVIRONMENT, generation: 0xAB_CDEF, from: 0xFFFF_FFFF };
        assert_eq!(Switch::unpack(s.pack()), s);
        let s = Switch { now: 3, was: 6, generation: 1, from: 7 };
        assert_eq!(Switch::unpack(s.pack()), s);
        assert_eq!(Switch::unpack(Switch::START.pack()), Switch::START);
    }

    #[test]
    fn a_change_holds_from_the_next_frame() {
        let env = SKIP;
        // At start: the environment's.
        let s = Switch::START;
        assert_eq!(s.at(0, env), (ENVIRONMENT, 0));
        // One in three asked while frame 10 is recorded: frame 10 (and a
        // list of frame 9 translated late) keep the environment's, 11 on is
        // one in three, under a new generation.
        let s = s.asked(3, 10, env);
        assert_eq!(s.at(9, env), (ENVIRONMENT, 0));
        assert_eq!(s.at(10, env), (ENVIRONMENT, 0));
        assert_eq!(s.at(11, env), (3, 1));
        assert_eq!(s.at(500, env), (3, 1));
        // One in six at 20, then off at 30: each a new generation (what
        // the atlas and the freeze knew is dropped).
        let s = s.asked(6, 20, env);
        assert_eq!((s.at(20, env), s.at(21, env)), ((3, 1), (6, 2)));
        let s = s.asked(ENVIRONMENT, 30, env);
        assert_eq!((s.at(30, env), s.at(31, env)), ((6, 2), (ENVIRONMENT, 3)));
        assert_eq!(config_of(s.at(31, env).0, env), SKIP.config);
    }

    #[test]
    fn the_same_thing_asked_again_keeps_its_generation() {
        // The launcher's variables are one frame in three: picking it in the
        // menu changes nothing on the card, the atlas keeps its turns.
        let env = Environment { config: EVERY3, freeze: true };
        let s = Switch::START.asked(3, 10, env);
        assert_eq!(s.at(10, env), (ENVIRONMENT, 0));
        assert_eq!(s.at(11, env), (3, 0));
        let s = s.asked(ENVIRONMENT, 40, env);
        assert_eq!(s.at(41, env), (ENVIRONMENT, 0));
    }

    #[test]
    fn a_change_asked_before_the_last_took_effect_replaces_it() {
        // Two steps of the menu within a frame: 1 in 3 then 1 in 6, both
        // while frame 10 is recorded. Frame 10 keeps the environment's; 1 in
        // 3 was never in effect.
        let env = SKIP;
        let s = Switch::START.asked(3, 10, env);
        let s = s.asked(6, 10, env);
        assert_eq!(s.at(10, env), (ENVIRONMENT, 0));
        assert_eq!(s.at(11, env), (6, 1));
        // And back to what frame 10 has: the same generation.
        let s = s.asked(ENVIRONMENT, 10, env);
        assert_eq!((s.at(10, env), s.at(11, env)), ((ENVIRONMENT, 0), (ENVIRONMENT, 0)));
    }

    #[test]
    fn a_change_is_over_eight_frames_on() {
        let env = SKIP;
        let s = Switch::START.asked(3, 10, env);
        assert_eq!(s.settled(11), None);
        assert_eq!(s.settled(18), None);
        let over = s.settled(19).expect("over");
        assert_eq!((over.now, over.was, over.generation), (3, 3, 1));
        assert_eq!(over.at(19, env), s.at(19, env));
        assert_eq!(over.settled(30), None);
        // The next change starts from it.
        let next = over.asked(ENVIRONMENT, 40, env);
        assert_eq!((next.at(40, env), next.at(41, env)), ((3, 1), (ENVIRONMENT, 2)));
    }

    #[test]
    fn the_names_of_the_choices() {
        assert_eq!(name(OFF), "every frame");
        assert!(name(SKIP.config).contains("LARP_SKIP_SHADOW_MESH"));
        assert!(name(EVERY3).starts_with("one frame in 3"));
        assert!(name(EVERY3).ends_with("frozen in between"));
    }
}
