<!-- Copy of the real-file measurement record kept with the plugin, 2026-12-29. Local paths are shortened. -->

# com-mta-race: released 1.1.0 on set A (M5)

Verdict: **FAIL**. The core follows its rules on real data (99.3 to 100% agreement with the answer key). It fails the usefulness criterion (0 of the top 20 rows are worth following up) and the docs criterion (two plugin.json sentences are false on real files).

## What was measured

- Released copy: `bn-measure/_released/com-mta-race`, tag 1.1.0, plugin.json version 1.1.0. `core/pairs.py` and `bn_adapter.py` are byte-identical (md5) to `git show 1.1.0:...`.
- Orchestrator status row, from `runs/factsA/_tools/orch_status.py` with `--plugins-root bn-measure/_released`, written to `runs/setA/com-mta-race/orch_status.json`: `com-mta-race version 1.1.0, location bn-measure/_released/com-mta-race, released_copy true`, binaryninja_imported false. The workspace checkout was not used.
- What actually ran is the released **core** (`core.report.analyze`), through the recon runner `recon/invoke/com-mta-race_run_core.py` in a child process. The BN adapter (`analyze_view`, which walks HLIL) was **not run**: there is no headless entry point, and our process never imports binaryninja. Everything the README says about the adapter is **not verified**.
- Payloads were built by `runs/setA/com-mta-race/_tools/cmr_measure.py` from pefile and capstone:
  - functions come from .pdata, plus vtable targets that have no .pdata entry;
  - this+offset loads and stores come from a linear sweep that tracks the registers holding the incoming rcx;
  - a `lock` prefix or `xchg` marks an access atomic;
  - a lock stack is pushed and popped on IAT calls, following the adapter's name rules: EnterCriticalSection and AcquireSRWLock* push, Leave and Release pop.
- Route A (bytes only): classes are vtables in read-only data (runs of 3 or more code pointers).
- Route B (BN facts `runs/factsA/<name>__<sha8>.json`): function names and starts come from the facts. Methods are the non-static MSVC member functions, grouped by class qualifier (the plugin's untyped-this fallback). The facts carry no member accesses, so accesses still come from the bytes. Route B is therefore a hybrid.
- Answer key: `oracle/com-mta-race/oracle.py`, run as a child process on the same facts. It checks atomicity at the byte level and sweeps locks in address order. Output is in `answers/com-mta-race/A/` (newly built; no key existed before) and `answers/com-mta-race/B/`.
- Model: Both was assumed (the plugin default). The host registry gives Both for every file, per the selection.
- Every command ran in under 20 s. No heavy.py run was needed: a first queued attempt waited on memory and was stopped by its task id.

## Files (set A, 12 selected)

| file | sha256 | route A | route B |
|---|---|---|---|
| combase.dll 10.0.26100.10248 | 760ac8db83a3c80bdb488068a9fe487b1446018748c5f1f8f740b4486e22bb2c | run | not run (no facts) |
| comsvcs.dll 2001.12.10941.16384 | 4d6dea23a6b1eb00362e6ab9f17038bcf6857538fdfcd71cb54988ba9c4dd96a | run | run |
| mimefilt.dll 2008.0.26100.9818 | c2aab77152193e505693559d0dfe040d7df38edd725fe561fd7effe15b0a1016 | run | not run (no facts) |
| msi.dll 5.0.26100.10248 | 2c0326e14438158ce46f0e72fbd93a668e1eeba71b3a287f22cceb92916ab7bf | run | not run (no facts) |
| sdengin2.dll 10.0.19041.2486 | ea5fb0a7750ac56c3469cb7495d511b4898c61c813ba3a6b3694389019d7fba4 | run | run |
| shell32.dll 10.0.26100.7623 | cb78e5443b3286528ef3d50c606795742be3269c318c65cbf38aab741f945808 | run | not run (no facts) |
| taskschd.dll 10.0.26100.5074 | 1e3292a4c58708ca4e3a73b82db0e9ca4a2c1fc640526b9a14337a1a55a36aa7 | run | run |
| usoapi.dll 10.0.18362.1216 | 2fdf1a6348ee83c84e81c8c8b8f746a6268e1941b1375cd2f89f0ae5d8d158c6 | run | run |
| Windows.System.SystemManagement.dll 10.0.26100.9818 | 10394004be7f158dc3fd95602a74516d73727d2c80c37ec78b346fff98639c83 | run | not run (no facts) |
| msi.dll 5.0.26100.3323 | 93290e23dd065fe0c865f69676c7285255aacaca6cd7657085f719a944a0d27f | run | not run (no facts) |
| msi.dll 5.0.26100.3624 | c3a699638db3f722be7e354c380343df74dfb52440267d1151ffdae664453589 | run | not run (no facts) |
| msi.dll 5.0.26100.3775 | 1e02d79f888332a4652c5b23ea4e399fb541cc33f47c16abf466ad45e129695a | run | not run (no facts) |

## Before-numbers per run

Route A rows: combase 4935, comsvcs 4226, mimefilt 129, msi(10248) 5256, sdengin2 2178, shell32 13424, taskschd 423, usoapi 10, W.S.SystemManagement 138, msi(3323/3624/3775) 3822 each. Total 42185 rows. Core wall time 0.12 to 0.93 s per file; extraction 0.0 to 8.8 s.

Route B rows: comsvcs 5406 (key 5397), sdengin2 3486, taskschd 1752, usoapi 111. Total 10755. Core wall time 0.13 to 0.43 s.

No crash, hang or empty output; every core exit code was 0. For every report, race_count equals the number of rows and high_severity equals the number of high rows. The one cap hit (combase, A: `offset 0x20: considered 1024 of at least 2046 methods`) was noted in the report, not dropped silently, and all of combase's rows still matched the key.

Route B fidelity:
- Function starts from the facts fall on .pdata starts: comsvcs 3693/5779 facts functions (3693 of 3879 pdata entries), sdengin2 2054/2648 (all 2054 pdata), taskschd 1518/2211 (1518 of 1580), usoapi 257/449 (all 257). The other facts functions are leaf functions, thunks or imports with no .pdata entry.
- The flagged store sites in the blind sample were decoded with capstone and match.
- The facts' HLIL was not cross-checked against member offsets (not done).

## Judgement (M5): numerator / denominator

| measure | route A | route B |
|---|---|---|
| right rows, all | 42185/42185 (100%) | 10675/10755 (99.3%) |
| right, severity high | 26220/26220 | 8927/8990 (99.3%) |
| right, severity medium | 15965/15965 | 1748/1765 (99.0%) |
| right, kind write-write | 7873/7873 | 1986/2003 |
| right, kind read-write RMW | 13608/13608 | 1981/1987 |
| right, kind read-write plain | 15965/15965 | 1748/1765 |
| right, kind reflexive | 4739/4739 | 4960/5000 |
| required places (high + RMW rows in the key) found | 20716/20716 | 5245/5274 (99.5%) |
| documented cases found | 1213/1213 | 484/490 (98.8%) |
| . interlocked store cleared | 889/889 | 186/186 |
| . exclusive-lock store cleared | 299/299 | 277/283 |
| . locks one field, writes another unlocked: still reported | 23/23 | 19/19 |
| . AcquireSRWLockShared does not protect | 2/2 | 2/2 |
| undecided | 0 | 0 |

The 80 route B mismatches come from two causes:
1. **sdengin2, 69 rows.** The core renames methods whose names are longer than MAX_NAME_LENGTH (1024 characters) to `method_<index>`, and warns `1 method: name missing or unusable, shown as method_<index>` (7 warnings). Example: in the HashMap<HSTRING,IPropertyValue> class, offset 0xb0, the pair `??0?$HashMap...` / `method_10` is write-write, high, RMW. The row exists but the method's identity is lost. Minor defect, not silent.
2. **comsvcs, 11 rows** (CProcessWatch::Register/UnRegister/EndProcess, wil::details::EnabledStateManager::OnTimer). This is a disagreement between the harness payload and the oracle, not a proven core defect:
   - The oracle's release regex does not recognise the wil RAII `??1?$unique_storage<...ReleaseSRWLockExclusive>` destructor, so it keeps the lock held. Example: the store at `0x18003ed0a`, this+0x28, in Register.
   - The harness, following the adapter's substring rule, popped the lock on a mangled callee name that contains `ReleaseSRWLockExclusive` only as a parameter type: `?RecordCachedUsageUnderLock@...` at `0x18008b3c8`. That made the store at `0x18008b3cd`, this+0x18, in OnTimer look unprotected, although it is between AcquireSRWLockExclusive (`0x18008b3ae`) and the real release (`0x18008b3d6`). Whether the real adapter, working on BN short names, does the same is **not verified**.

Route A agreement is 100% because the core and the oracle apply the same documented rules to identical inputs. It shows the core's rule engine is faithful. It does not show that the adapter's IL walk is accurate.

**Blind check from bytes** (fixed order, every k-th row; 30 from B and 15 from A, 45 in all; severity not used): 45/45 right, 0 undecided. For each row the check confirmed that the instruction at the store address writes this+off with no lock prefix and no exclusive lock held, that the partner method reads or writes the offset in the stated shape, and that an RMW really has a read and a write in one method. Caveat: the blind checker uses the same register-alias idea as the extractor, so the two are not fully independent.

**Auditor read of the top 20** (ranking: coclasses by high-severity count, then Report.rows order; route B, round-robin over the 4 files): **0/20 worth following up.**
- Rows 1, 5, 9, 13, 17: the `CNonRootTransactionStream` constructor against itself.
- Rows 2, 6, 10, 14, 18: `CBsString` string helper methods.
- Rows 3, 7, 11, 15, 19: the `std::basic_string` destructor, append, assign and _Copy.
- Rows 4, 8, 12, 16, 20: `wil::ResultException` constructors and destructor.

None of these is a method of a COM coclass touching state shared across MTA threads. Constructors, destructors and value-type helpers fill the top of the ranking. Plain imports, strings or xrefs would not produce member-offset pairs, so the plugin does show something they do not; but on these files nothing it shows at the top is worth following.

## Pass line

| criterion | result |
|---|---|
| >=95% right among highest severity | PASS (A 100%, B 99.3%) |
| >=85% right among all rows | PASS (A 100%, B 99.3%) |
| >=85% of required places found | PASS (A 100%, B 99.5%) |
| >=80% of documented cases found | PASS (A 100%, B 98.8%) |
| no crash/hang/silent cut/wrong count | PASS (cap noted; renames warned) |
| >=5 of top 20 worth following up, and shows more than plain views | FAIL (0/20; it shows more, but only noise) |
| every README/plugin.json sentence true | FAIL (see below) |

## Sentences not true on real files

1. plugin.json longdescription: "ranks method pairs ... highest for read-modify-write lost updates". Within a coclass, rows are ordered by severity and then offset, so non-RMW high rows come before RMW rows. Example: usoapi `?$CComObject@VCAutomaticUpdates@@@ATL`: the `??1...` destructor self-pair at 0x0 (high, RMW no) comes before the destructor self-pair at 0x40 (RMW yes). Coclasses with this inversion: comsvcs 158, sdengin2 104, taskschd 44, usoapi 8 (route B).
2. plugin.json Feature: "clears a write that an EnterCriticalSection, AcquireSRWLock* or interlocked operation dominates". A store under AcquireSRWLockShared is not cleared: 2/2 real instances on route A and 2/2 on route B were still reported. This matches the README and locks.py, but contradicts the "AcquireSRWLock*" wording.

Checked and true on the core path: Apartment and Main give 0 rows, with only RMW notes (usoapi B payloads: 0 rows, 48 notes); Neutral and Unknown give 111 rows, the same as Both; interlocked and exclusive-lock writes are cleared; "a method that locks one field but writes another unlocked" is caught; reached caps are noted as "at least N".

Not verified: every adapter and UI sentence (HLIL reading, grouping by pointer type, commands, settings, prompts, the combined-report ordering, the quiet-summary line, and the flag on 'Unknown' in Markdown).

## Defects

- D1 (docs): the plugin.json RMW-first ranking claim is false (example above).
- D2 (docs): the plugin.json "AcquireSRWLock*" claim is false for the shared mode.
- D3 (usefulness): on real COM servers the ranking is dominated by constructors, destructors and value-type helpers (std::basic_string, CBsString, wil::ResultException). The reflexive row for every unprotected writer floods the output: route B has 5000 of 10755 rows reflexive. Nothing separates object construction and teardown, which no other thread can reach, from shared state.
- D4 (minor): names over 1024 characters are replaced by `method_<index>`. This is common for WRL/WinRT template names: sdengin2, 69 rows. A warning is given, but the method is no longer identifiable.
- Open question for the adapter: whether lock-release detection by substring misfires on demangled or mangled callee names that mention `ReleaseSRWLockExclusive` as a parameter type (comsvcs OnTimer, 0x18008b3c8). It needs a live BN run: needs setB/BN.

weak_point_status: not applicable (com-mta-race is not one of the listed weak points).

Artifacts: `runs/setA/com-mta-race/<name>__<sha8>.json` (route A rows), `runs/setA/com-mta-race/B/*.json` (route B rows), `_work/` (facts and payloads), `_judge.json`, `_routeA_stdout.txt`, `_routeB_stdout.txt`, `answers/com-mta-race/{A,B}/`.

## Set B decision

Independent deciding judge, 2026-12-29. Tool: `_decideB/com-mta-race/_tools/decide_b.py` (reuses the set A extractor `cmr_measure.PE/build` and judge helpers `cmr_judge.key/kind/documented`; grepped clean of Qt names), run once through heavy.py, exit 0. Output: `_decideB/com-mta-race/_decide.json`, rows/payloads/answer keys in `_decideB/com-mta-race/_work/`.

- RELEASED = `git archive 1.1.0` to `_decideB/com-mta-race/released` (plugin.json version 1.1.0).
- FIXED = workspace HEAD `132beda` (clean tree). Changes from 1.1.0 to HEAD: README.md and plugin.json wording, plus docstring-only edits in `core/normalize.py`, `core/rmw.py`, `bn_adapter.py` and `plugin.py`. No rule logic changed.
- Neither core imports binaryninja (`com_mta_race/__init__.py` has no imports, `core/` has no binaryninja reference). The runner and scope are the same as on set A: core only, in a child process.
- Answer key: frozen `oracle/com-mta-race/oracle.py`, child process, on the same facts as the core (route A from bytes; route B from `runs/factsB/<name>__<sha8>.json` + bytes). Model assumed: Both.
- **Released and fixed rows are byte-identical on all 16 runs** (sha256 of each rows file compared).

### Files (set B, 11 selected)

| file | sha256 | route A | route B |
|---|---|---|---|
| rpcrt4.dll 10.0.26100.10248 | ef2659839f09392846c24488d498f6cf0da8a34db433f07fc7e374d46f16f538 | run | run |
| sysmain.dll 10.0.26100.10068 | 5315ab473e9669af1bf2b55e8977077dc6a6870842543f82e21cf0cdea312996 | run | run |
| usosvc.dll 10.0.18362.53 | 35fcf37639de5630be5f33be160156deaa627ccfb77114088584a69fb5b5cd6e | run | run |
| windows.storage.dll 10.0.26100.10248 | 548ea605a0321f4500e1266eced4b9de115f475b14449530f967e7aea640f3d4 | run | not run (no facts) |
| rpcrt4.dll 10.0.22000.1157 | 423f3d3a210434c4a57c206125f8b71d066251b58fe2e69a5b2e5a54934989f0 | run | not run (no facts) |
| rpcrt4.dll 10.0.22000.434 | dbfe89e7ccffe480b5b857ab8aea288055f6b0f7b4726dacadcbd38b110b9de2 | run | not run (no facts) |
| rpcrt4.dll 10.0.22000.613 | fef5e24bdbb7f897fda4b049e09107ab09f50bb11544adce6ac29ad84303ec32 | run | run |
| usosvc.dll 10.0.26100.10068 | 91ef3c2445eb5766751bf39643bdf26f9826acfcb94f7899c8aa983b99e3c26d | run | run |
| aadjcsp.dll (System32 filler) | edd91e79b8d1af1ba34dce33a91022c1be121b78d14d867e056de760e4451229 | run | not run (no facts) |
| AboveLockAppHost.dll (System32 filler) | 966346858db886c07b4e18d879ec82fe28608f1b714584a514a2a6b403051919 | run | not run (no facts) |
| ActivationManager.dll (System32 filler) | d9186eec0c827e58719179463f77862b68d8c7722728d2880086370f3a9d798a | run | not run (no facts) |

### Numbers (released = fixed, identical rows)

| measure | route A (11 files) | route B (5 files) |
|---|---|---|
| right rows, all | 15254/15281 (99.82%) | 9093/9093 (100%) |
| right, severity high | 12073/12074 (99.99%) | 6401/6401 |
| right, severity medium | 3181/3207 (99.19%) | 2692/2692 |
| required places (high + RMW in key) found | 9281/9281 | 3569/3569 |
| documented cases found | 956/957 (99.9%) | 548/548 |
| . interlocked store cleared | 646/646 | 119/119 |
| . exclusive-lock store cleared | 257/258 | 320/320 |
| . locks one field, writes another unlocked | 46/46 | 93/93 |
| . AcquireSRWLockShared does not protect (still reported) | 7/7 | 16/16 |
| crash / hang / nonzero exit | 0/11 | 0/5 |
| race_count and high_severity match rows | 11/11 files | 5/5 files |
| warnings (caps, renamed names) | 0 | 0 |
| reflexive rows | 3646/15281 (23.9%) | 3145/9093 (34.6%) |
| top 20 worth following up | <=3/20 (see below) | 0/20 |

The 27 route A mismatches are all in usosvc.dll 10.0.18362.53, class `vtbl_1800579c8`, offset 0x18, method `sub_180035160`: the store at 0x180035196 sits between `_Mtx_lock` (0x180035184) and `_Mtx_unlock` (0x1800351b4). The harness payload passes the raw name `_Mtx_lock` as the lock, and the core's `locks.is_acquiring_lock` does not recognise it, so the store is reported (reflexive plus 26 pairs); the oracle counts it as protected. The live adapter maps `_mtx_lock` to `AcquireSRWLockExclusive` before handing it to the core (`bn_adapter._LOCK_WRAPPERS`), so on the live path this is very likely a harness artifact. For a headless caller that passes raw lock names it is a real gap. Counted as wrong.

### Top 20 (auditor read)

- Route B (round-robin over 5 files, plugin ranking): 0/20. Rows are constructor and destructor self-pairs of `OSF_SCALL` and `OSF_CCALL` (rpcrt4), the `wil::details_abi::RawUsageIndex` constructor and its `SetBuffer`, `RecordUsageInternal` and `FindInsertionPointOrIncrement` (wil feature-usage telemetry, whose lock is taken by the caller, which is not modelled), and `std::basic_string` internals (`_Construct_lv_contents`, `_Become_small`, `append`, `operator=`). All 20 are object setup, teardown or value-type internals.
- Route A (vtable-grouped `sub_` names): 16 of 20 are offset 0x0 writes, which in a vtable class is the vptr store of a constructor or destructor (inferred from the offset alone). 2 are `NdrComplexArrayUnmarshall` / `NdrConformantStringUnmarshall` at 0x8 in an NDR routine table. 3 rows (aadjcsp `sub_18000af00`/`sub_18000b800` at 0x10 and AboveLockAppHost `sub_18003a490` at 0x10) were not inspected. So at most 3/20.
- The plugin does show things plain imports, strings or xrefs do not (member-offset pairs). But the top of the ranking is noise on set B, as it was on set A.

### Pass line, both versions

| criterion | released 1.1.0 | fixed 132beda |
|---|---|---|
| >=95% right among high | PASS (A 99.99%, B 100%) | PASS (same) |
| >=85% right among all | PASS (A 99.82%, B 100%) | PASS (same) |
| >=85% required found | PASS (100% / 100%) | PASS (same) |
| >=80% documented found | PASS (99.9% / 100%) | PASS (same) |
| no crash/hang/silent cut/wrong count | PASS | PASS |
| >=5 of top 20 worth following up | FAIL (B 0/20, A <=3/20) | FAIL (same) |
| every README/plugin.json sentence true on set B | FAIL: "highest for read-modify-write lost updates" is false (RMW row after a non-RMW high row in 140/551 coclasses on B and 163/514 on A), and "AcquireSRWLock*" clears is false for shared mode (16/16 B, 7/7 A still reported) | FAIL, narrower. The two sentences above are corrected and true on set B: high = write-write or RMW, medium = plain read-write (2692/2692 B, 3207/3207 A); shared SRW is not cleared. Still not true on set B: the new limitation text "about half of all rows reflexive" (set B: 34.6% B, 23.9% A; this describes set A). `_Mtx_lock counts as an exclusive lock` holds only on the adapter path, not for a raw-name headless payload. Every adapter and UI sentence is not verified. |

weak_point_confirmed: the set A defects reproduce on set B. D1 (rank inversion) and D2 (shared SRW) are reproduced on the released docs. D3 (top of the ranking is constructors, destructors and value-type helpers, reflexive flood) is reproduced: 0/20 on B. D4 (names over 1024 characters) is not reproduced: 0 warnings on set B. The fix addresses only the docs (it documents D1 to D4) and changes no behaviour.

Decision: **candidate-for-withdrawal**. The core is faithful to its rules (99.8 to 100% agreement), but on two held-out COM server sets nothing at the top of its output is worth following up, and the fix only rewords the claims. The README now says so itself ("none worth following up. Expect to filter the report by hand"). If the owner prefers to keep it with reduced claims, the "about half reflexive" sentence must still be made true.

Not verified on set B: the live adapter (`analyze_view`, HLIL walk, type-based grouping, `_LOCK_WRAPPERS` canonicalisation, the mangled-name release substring question); route B for 6 files with no facts; the 3 route A top-20 rows named above; the vptr reading of offset 0x0 rows (inferred from the offset alone); UI commands and settings.

## Final record summary (2026-12-29)

Finalized from this record and the run, fix and decide outputs on disk. No new measurement was run for this summary; anything not on disk is marked not measured.

### Before numbers (set A, released version)
- In the sections above: "Before-numbers per run"; "Judgement (M5): numerator / denominator".

### After numbers, set A (fixed version)
- Not measured: no after-fix run on set A is on disk. Only the released version was measured on set A.

### After numbers, set B (released and fixed versions)
- In "Set B decision" above, subsections: "Files (set B, 11 selected)"; "Numbers (released = fixed, identical rows)"; "Top 20 (auditor read)"; "Pass line, both versions".
- Final verdict: the Decision paragraph at the end of "Set B decision".

### Files used, with sha256
- The two file tables above list 12 set A files and 11 set B files, each with its sha256.

### Fixes applied
- Commit 132beda (2026-12-29) "Correct the ranking and shared-lock wording and document report limits": 2 files changed, 19 insertions(+), 2 deletions(-). Files: README.md, plugin.json. It was a local commit, later folded into the single commit that adds this record. Named in the set B section as FIXED: yes.

### Not verified
- After-fix numbers on set A: not measured.
- The BN adapter (`analyze_view`) and every UI feature did not run on either set. The lists are under "What was measured", "Sentences not true on real files" and the set B section.
- The lock-release substring question for comsvcs OnTimer (`0x18008b3c8`) is still open and needs a live BN run.
- 14 file-table rows above are marked not run (no facts for that file): 8 in set A and 6 in set B.
