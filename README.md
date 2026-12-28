# COM MTA Shared-State Race Finder

COM MTA Shared-State Race Finder reads the High Level IL of the open binary
and lists candidate pairs of methods that access the same `this + offset`
member, where at least one side writes it outside a recognised lock, for
classes assumed to run in the multithreaded apartment (MTA). It is an
inventory for manual review: a listed pair is not a proven race, and on the
real COM servers it was tried on, the pairs at the top of the report were not
worth following up (see Limitations).

A COM coclass whose registered `ThreadingModel` is `Both`, `Free` or `Neutral`
can be entered on several MTA threads at once, so two of its methods (or one
method on two threads) that read and write the same member without
synchronisation are worth a closer look. The extension keys the listing to the
assumed apartment model, tells loads from stores in each method, leaves out a
write made under a recognised exclusive lock call or passed to a call whose
name says it is interlocked, leaves out constructors and destructors, and
orders the remaining pairs by a severity heuristic. It does not check that a
class is a registered coclass, and it does not recognise LOCK-prefixed
interlocked instructions that Binary Ninja shows as plain arithmetic, so such
writes are still listed. The pair shape follows "COMRace" as described by Gu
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
stripped binary does not always carry the registration. The result is an
ordered report of the candidate pairs (the report calls them racing pairs;
each is a candidate to review, not a confirmed race), each with the offset, the conflict
kind (write-write or read-write), whether it forms a read-modify-write and,
when known, the address of the unsynchronised store. Write-write and
read-modify-write pairs are rated high and other read-write pairs medium;
within a coclass the pairs are ordered by severity and then by offset, so a
read-modify-write pair is not necessarily listed before other high pairs.
Coclasses with the most
high-severity pairs are listed first; coclasses with nothing to report are
named in one summary line at the end.

## Settings

Settings are under `Settings > COM MTA Race Finder`.

| Key | Title |
| --- | --- |
| `com_mta_race.defaultThreadingModel` | Assumed ThreadingModel |

`com_mta_race.defaultThreadingModel` is the apartment model assumed when the
registered one is not supplied: `Both`, `Free` and `Neutral` are treated as
able to run concurrently in the MTA, while `Apartment` and `Main` are
serialised by COM and are not reported. `Unknown` (or any unrecognised model)
is treated as able to run concurrently in the MTA and is flagged in the report.

## Limitations

- The plugin lists candidates for review. It does not prove that a race
  exists, that two threads can reach the pair at the same time, or that a
  listed pair has any security impact. Check each pair by reading the methods
  and, where possible, with dynamic analysis.
- A function is treated as a method when its first parameter is a pointer; this
  groups by the pointer type's name, so interfaces sharing an object layout are
  grouped together and non-method functions with a leading pointer parameter can
  appear. A group is not checked to be a registered COM coclass: in Binary
  Ninja on one COM server, 60 groups were reported, and most were not coclasses
  (`type_info`, `std::bad_alloc`, `CONTEXT`, `int32_t`, lambdas and `wil`
  library internals), each with the same assumed `ThreadingModel`. Give the
  `this` parameter a real type for the best grouping.
- Interlocked writes are recognised only as arguments of a call whose name
  contains `Interlocked`. A LOCK-prefixed instruction (`lock inc`,
  `lock xadd`, as compiled for `InterlockedIncrement` and reference counts)
  that Binary Ninja's High Level IL shows as plain arithmetic on the member is
  not recognised, so such writes are listed as unprotected. In Binary Ninja on
  one COM server, all 8 such reference-count sites (`AddRef` / `Release`) were
  listed. Do not rely on the listing to clear interlocked writes. A headless
  caller can mark such an access with the `atomic` field in the analysis data.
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
- Constructors and destructors are left out of the pairing, recognised by
  name only: an MSVC mangled constructor or destructor (`??0`, `??1`, `??_D`,
  `??_E`, `??_G`), a demangled `~Name`, a compiler `deleting destructor'`, or a
  method named like its own class (`CFoo::CFoo`). The reason is that a COM
  object is not reachable from another thread while it is being built or after
  its last reference is released. A constructor or destructor without such a
  name (`sub_...` in a stripped binary) is still paired, and one that does
  publish `this` early is no longer listed.
- Value-type helpers (string, buffer and error classes) are not told apart from
  methods that can run on several MTA threads at once, and every method that
  writes a member unprotected is also listed against itself (a reflexive pair).
  Before constructors and destructors were left out, the top of the ranking on
  real COM servers (with a public PDB, so methods are grouped by class name)
  was taken up by such rows (for example `std::basic_string`,
  `wil::ResultException` and constructor self-pairs), none worth following up.
  This has not been measured again since. Expect to filter the report by hand.
- A method name longer than 1,024 characters (common for WRL and WinRT
  template names) is shown as `method_<index>` with a warning, so its rows can
  no longer be matched to the method by name.
- Lock release is recognised by the callee name, so a callee whose name only
  mentions a release function (for example as a parameter type in a mangled
  name) may be taken as a release; this has not been checked in Binary Ninja.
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
read-modify-write discrimination, name-based lock and interlocked-call
clearing, and an ordered listing of candidate method pairs in a Binary Ninja
extension with a pure core that can also run headless.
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
