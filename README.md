# COM MTA Shared-State Race Finder

Rank the COM coclass methods that can race on shared object state when the
object runs in the multithreaded apartment (MTA).

A COM coclass whose registered `ThreadingModel` is `Both`, `Free` or `Neutral`
can be entered on several MTA threads at once. When two such methods (or the
same method on two threads) read and write the same `this + offset` member
without synchronisation, their updates interleave and one is lost. This
extension keys the analysis to the apartment model, tells loads from stores over
the supplied High Level IL, clears writes that a lock or an interlocked
operation dominates, and ranks the conflicting method pairs. This is the
"COMRace" shape described by Gu et al. (USENIX Security 2022).

The analysis core is pure Python and takes structured analysis data (the
coclass's methods, their member loads and stores, and whether a lock dominates
each access), so the same core runs inside Binary Ninja and headless from an
orchestrator that supplies the data.

## Installation

Install via the Extension Manager (`Plugins > Manage Extensions`), or clone this
repository into your user plugins folder:

- Linux: `~/.binaryninja/plugins`
- macOS: `~/Library/Application Support/Binary Ninja/plugins`
- Windows: `%APPDATA%\Binary Ninja\plugins`

## Usage

The commands are under `Plugins > COM MTA Race Finder`:

- `Plugins > COM MTA Race Finder > Find MTA Shared-State Races...` scans every
  candidate coclass in the binary. A function is a candidate method when its
  first parameter is a pointer (the `this` pointer); methods are grouped by the
  type of that pointer.
- `Plugins > COM MTA Race Finder > Find MTA Races for This Coclass...` is a
  function command (right-click a function): it analyses the coclass of that
  function's `this` pointer.

Both commands ask which `ThreadingModel` to assume for the coclasses, because a
stripped binary does not always carry the registration. The result is a ranked
report of the racing method pairs, each with the shared offset, the conflict
kind (write-write or read-write) and whether it forms a read-modify-write.

## Settings

Settings are under `Settings > COM MTA Race Finder`.

| Key | Title |
| --- | --- |
| `com_mta_race.defaultThreadingModel` | Assumed ThreadingModel |

`com_mta_race.defaultThreadingModel` is the apartment model assumed when the
registered one is not supplied: `Both`, `Free` and `Neutral` can race in the
MTA, while `Apartment` and `Main` are serialised by COM and are not reported.
`Unknown` (or any unrecognised model) is treated as able to race in the MTA and
is flagged in the report.

## Limitations

- The plugin reports a candidate, not a proven race. Confirm a finding by
  reading the methods and, where possible, with dynamic analysis.
- A function is treated as a method when its first parameter is a pointer; this
  groups by the pointer type's name, so interfaces sharing an object layout are
  grouped together and non-method functions with a leading pointer parameter can
  appear. Give the `this` parameter a real type for the best grouping.
- Lock dominance in the in-view analysis is a bounded heuristic: a running depth
  over the High Level IL raised by `EnterCriticalSection` / `AcquireSRWLock*`
  and lowered by their release calls. A lock taken across a branch, a lock held
  in a callee, and `WaitFor*` waits are not modelled here. Precise dominance
  (from a dominator tree) is used when it is supplied through the analysis data
  on the orchestrator path.
- The registered `ThreadingModel` is assumed from the setting or the prompt when
  it is not supplied; a misread model changes whether a coclass is reported.
- Only direct `this->member` accesses are counted; a member reached through an
  aliased copy of `this` is not. When `this` is untyped (`void*`, `int64_t*`),
  accesses written as `*this`, `*(this + 0x8)` or `this[1]` (scaled by the
  element size) are counted by offset, and all such methods are grouped under
  the pointer type's name (for example `void` or `int64_t`); other untyped
  forms are not counted.

## Prior art

This idea has a direct predecessor and several adjacent tools; it is credited
here and claims nothing as first or only.

- COMRace, Gu et al., USENIX Security 2022
  (https://www.usenix.org/conference/usenixsecurity22/presentation/gu-fangming):
  the originating technique, static detection of thread-unsafe COM interface
  methods keyed to the apartment model, followed by proof-of-concept synthesis.
  No public source release was found.
- COMRaceConditionSeeker, hyjun0407 (no stated license)
  (https://github.com/hyjun0407/COMRaceConditionSeeker): an IDAPython script
  that screens `this`-methods free of a fixed list of lock imports and prints
  their shared `this + offset` sets grouped by the `this` type.
- COMpanion, Vector 35 (MIT): built-in Binary Ninja COM type recovery (GUIDs,
  `CoCreateInstance` / `CoGetClassObject` typing).
- OleView.NET and NtObjectManager, James Forshaw, Google Project Zero (MIT):
  COM registration enumeration (including the registered `ThreadingModel`) and
  runtime attack-surface work.
- MS-RPC-Fuzzer, warpnet; Dranzer, CERT/CC: MS-RPC and ActiveX/COM dynamic
  fuzzing.

This extension combines `ThreadingModel` gating, load/store and
read-modify-write discrimination, lock and interlocked dominance, and ranking of
conflicting method pairs in a Binary Ninja extension with a pure core that can
also run headless.
No code from these projects is used; this implementation follows the public COM
in-process-server threading documentation and Binary Ninja's documented IL and
dominator APIs. This extension is not affiliated with or endorsed by Vector 35,
Google, or the authors of the projects above.

## Development

Run the tests the way CI does, under each of Python 3.10 to 3.13:

```
python -m pip install pytest "coverage[toml]"
python -m coverage run -m pytest tests/
python -m coverage report
```

Core line and branch coverage must stay at or above 90% (`fail_under = 90`).

Opt-in test variables (all off by default):

| Variable | Effect |
| --- | --- |
| `BN_API_PATH` | Path to a Binary Ninja `python` directory, so `test_api_conformance.py` checks the stand-in against the real API. |

## License

MIT. Third-party material used only for development and testing, each with its
notice:

- `.github/workflows/release.yml` is Vector 35's `Vector35/sample_plugin`
  release workflow, copied unmodified; see `.github/PROVENANCE.md`.
- `tests/fake_binaryninja/` is a stand-in for the Binary Ninja Python API
  (`Vector35/binaryninja-api`, MIT License), written for this repository; see
  `tests/fake_binaryninja/PROVENANCE.md`.

MIT, see [LICENSE](LICENSE).
