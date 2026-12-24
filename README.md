# COM MTA Shared-State Race Finder

COM MTA Shared-State Race Finder reads the High Level IL of the open binary
and ranks the COM coclass method pairs that can race on shared `this + offset`
state when the object runs in the multithreaded apartment (MTA).

A COM coclass whose registered `ThreadingModel` is `Both`, `Free` or `Neutral`
can be entered on several MTA threads at once. When two such methods (or the
same method on two threads) read and write the same `this + offset` member
without synchronisation, their updates can interleave and one can be lost. The
extension keys the analysis to the apartment model, tells loads from stores in
each method, clears writes that a lock or an interlocked operation dominates,
and ranks the conflicting pairs. This is the "COMRace" shape described by Gu
et al. (USENIX Security 2022).

The analysis core is pure Python. It takes structured analysis data (the
coclass's methods, their member loads and stores, and whether a lock dominates
each access), so the same core runs inside Binary Ninja and headless from a
caller that supplies the data, such as
[bn-orchestrator-mcp](https://github.com/y637F9QQ2x/bn-orchestrator-mcp).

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
  type of that pointer. When that pointer is untyped (`void*`, `int64_t*`), a
  method whose symbol name is qualified (`CFoo::Method`, for example from a
  public PDB) is grouped under its class (`CFoo`) instead.
- `Plugins > COM MTA Race Finder > Find MTA Races for This Coclass...` is a
  function command (right-click a function): it analyses the coclass of that
  function's `this` pointer.

Both commands ask which `ThreadingModel` to assume for the coclasses, because a
stripped binary does not always carry the registration. The result is a ranked
report of the racing method pairs, each with the shared offset, the conflict
kind (write-write or read-write), whether it forms a read-modify-write and,
when known, the address of the unsynchronised store. Coclasses with the most
high-severity pairs are listed first; coclasses with nothing to report are
named in one summary line at the end.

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
- Lock dominance in the in-view analysis is a bounded heuristic: a stack of held
  locks over the High Level IL, pushed by `(Try)EnterCriticalSection` /
  `AcquireSRWLock*` and popped by their release calls. A shared (reader)
  `AcquireSRWLockShared` does not protect a write. The out-of-line ATL and C++
  runtime wrappers `CComCriticalSection`, `CComAutoCriticalSection` and
  `CComSafeDeleteCriticalSection` `Lock`/`Unlock`,
  `CComObjectRootEx<CComMultiThreadModel>::Lock`/`Unlock`,
  `_Mtx_lock`/`_Mtx_unlock` and `std::mutex::lock`/`unlock` count as
  exclusive locks; other wrappers do not. A lock taken across a branch, a lock
  held in a callee, and `WaitFor*` waits are not modelled here. A headless
  caller can supply precise dominance (from a dominator tree) instead, in the
  `dominated_by_lock` field of each access in the analysis data.
- The registered `ThreadingModel` is assumed from the setting or the prompt when
  it is not supplied; a misread model changes whether a coclass is reported.
- Only direct `this->member` accesses are counted; a member reached through an
  aliased copy of `this` or through a pointer member (`this->p->x`) is not. A
  member of an embedded struct (`this->inner.x`) and a constant index into an
  embedded array (`this->arr[2]`) are counted at their own offset; a variable
  index counts as a read of the whole array member. When `this` is untyped
  (`void*`, `int64_t*`), accesses written as `*this`, `*(this + 0x8)` or
  `this[1]` (scaled by the element size) are counted by offset, and the methods
  are grouped by the class in their symbol name when it has one, otherwise
  under the pointer type's name (for example `void` or `int64_t`); other
  untyped forms are not counted.
- Work is capped so a large binary cannot stall the scan: at most 200,000
  functions per view, 4,096 methods per coclass, 8,192 member accesses and
  200,000 High Level IL nodes per method, 1,024 methods per member offset, and
  20,000 ranked pairs per coclass. Every cap that is reached is logged and noted
  in the report as "at least N", so nothing is left out silently.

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

Run the tests as `.github/workflows/ci.yml` defines them, under each of Python
3.10 to 3.13:

```
python -m pip install pytest "coverage[toml]"
python -m coverage run -m pytest tests/ -v
python -m coverage report
```

Core line and branch coverage must stay at or above 90% (`fail_under = 90`).

Opt-in test variables (all off by default):

| Variable | Effect |
| --- | --- |
| `BN_API_PATH` | Path to a Binary Ninja `python` directory, so `test_api_conformance.py` checks the stand-in against the real API. |

## License

Third-party material is used only for development and testing, and each item
carries its notice:

- `.github/workflows/release.yml` is Vector 35's `Vector35/sample_plugin`
  release workflow, copied unmodified; see `.github/PROVENANCE.md`.
- `tests/fake_binaryninja/` is a stand-in for the Binary Ninja Python API
  (`Vector35/binaryninja-api`, MIT License), written for this repository; see
  `tests/fake_binaryninja/PROVENANCE.md`.

MIT, see [LICENSE](LICENSE).
