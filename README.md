# Masar XER Kit

**Check, fix, recalculate and print Primavera P6 `.xer` schedule files without having P6.**

Masar XER Kit is a free tool for planners, project managers, QA/QC and tender teams who receive programmes as `.xer` files but have no P6 licence at hand. It comes in three forms:

- **A Claude plugin.** You ask Claude in plain language, for example "rename A1070", "add an activity after the foundations", "check this programme" or "print me an A3 Gantt". Claude does the edit, recalculates and checks the result.
- **A command-line tool.** `xerkit.py` is one Python file that uses only the standard library, so there is nothing to install. It runs on Windows (x64 and ARM64), macOS and Linux.
- **A read-only viewer.** `tools/xer-viewer.html` opens any `.xer` in Chrome or Edge. The file is read on your computer and never uploaded.

![Sample Gantt printed by Masar XER Kit](docs/sample-villa-gantt.png)

> Not affiliated with or endorsed by Oracle. Primavera and P6 are trademarks of Oracle Corporation. Masar XER Kit reads and writes the `.xer` file format.

---

## Why it can be trusted

| Check | Result |
|---|---|
| **P6 accepts files edited by the kit** | A 290-activity tender programme had 56 activities and 95 relationships added outside P6. It was imported into P6 and exported again, and all activities and relationships came back intact. |
| **Same dates as P6** | Early dates, late dates and total float matched P6 exactly on 7 real construction programmes from 225 to 6,856 activities. On an eighth programme, 848 of 850 activities matched. |
| **Nothing else is disturbed** | Every line you do not change is written back byte-for-byte. Reading and saving an untouched file gives an identical file (`roundtrip`). |

## What it does

| Command | What it does |
|---|---|
| `summary file.xer` | Tables and row counts in the file |
| `validate file.xer` | Errors and warnings: broken references, duplicate IDs, logic loops, open starts and finishes, constraints, names over the P6 length limits |
| `cpm file.xer` | Recalculates every date and float (the F9 step) and reports any difference from the dates stored in the file |
| `reschedule in.xer out.xer` | Writes the recalculated dates and float into a new file |
| `diffcode a.xer b.xer` | Compares two versions by Activity ID: added or removed activities, renamed activities, changed durations, dates and relationships |
| `diff a.xer b.xer` | Compares by internal ID (two files from the same export) |
| `roundtrip file.xer` | Proves read + write is byte-identical |
| `gantt file.xer out.html` | One-page interactive Gantt (HTML) |
| `ganttpdf file.xer out.pdf "Title" "Subtitle"` | A3 landscape Gantt PDF: a summary page (WBS levels 1–2 and milestones), then detail pages with full Activity IDs and names, Orig Dur / Start / Finish / Total Float, an M1…Mn timescale and the critical path in red. Needs Edge or Chrome. |

## Install

### As a Claude plugin (Claude Code, the Claude desktop app)

Add this repository as a plugin marketplace, then install the plugin:

```
/plugin marketplace add syedmzak/masar-xer-kit
/plugin install masar-xer-kit@masar-xer-kit
```

### As a skill on claude.ai

Download `masar-xer-kit.skill` from the [Releases](../../releases) page and upload it in claude.ai Settings, in the Skills section. Code execution must be turned on.

### On its own (no Claude)

Download `tools/xerkit.py` (or `xerkit.py` from the [Releases](../../releases) page) and run it with Python 3.8 or later:

```
python xerkit.py --help
```

## How a fix is done (the safe procedure)

This is the procedure the plugin follows every time. Follow the same steps if you use the tool by hand.

1. **Copy** the planner's file. Never edit the original.
2. **Inspect:** run `validate` and `cpm`. If `cpm` already reports differences, the file's own dates do not agree with its logic and calendar, and they would move as soon as someone presses F9.
3. **Edit** the copy: only the fields the fix needs.
4. **Reschedule**, if a duration, relationship, lag or calendar changed.
5. **Check:** `validate` must show 0 errors, and `cpm` must report that all dates and float match.
6. **Compare:** `diffcode` against the original must list only the intended changes.
7. **Look:** print the Gantt and check it.
8. **Hand over** the file with a change log (Activity ID, field, old value, new value). The planner imports it into P6 and presses F9 as the final confirmation.

## Editing from Python

```python
import xerkit as k
x = k.Xer('copy.xer')

t = x.find('TASK', task_code='A1070')[0]
x.set(t, 'task_name', 'Backfill, compaction and slab on grade', 'client comment 12')
x.set(t, 'target_drtn_hr_cnt', '80'); x.set(t, 'remain_drtn_hr_cnt', '80')   # 10 days x 8 h

pid = x.get(t, 'proj_id')
x.add_row('TASKPRED', {'task_pred_id': x.next_id('TASKPRED'), 'task_id': '2008', 'pred_task_id': x.get(t, 'task_id'),
                       'proj_id': pid, 'pred_proj_id': pid, 'pred_type': 'PR_FS', 'lag_hr_cnt': '0'})

k.reschedule(x)      # same as F9
x.save('out.xer')
print(x.log)         # change log: (table, id, field, old, new, note)
```

The full API and rules are in [`SKILL.md`](plugins/masar-xer-kit/skills/masar-xer-kit/SKILL.md).

## Repository layout

| Path | What it is |
|---|---|
| `tools/xerkit.py` | The tool (also attached to each release) |
| `tools/xer-viewer.html` | Read-only viewer |
| `samples/sample-villa.xer` | Made-up sample project |
| `plugins/masar-xer-kit/` | The Claude plugin: instructions only. On first use Claude downloads `xerkit.py` from the release and checks its SHA-256 before running it. |
| `docs/` | Sample Gantt (PDF and picture) |

## How it works (in brief)

- **Lossless file model.** An `.xer` is a tab-separated text file with tables (`%T`), field lists (`%F`) and rows (`%R`). The kit keeps every original line exactly as read. Only rows you change are rebuilt, and only in the fields you set. That is why P6 accepts the result.
- **Calendars.** Each calendar's working week, working hours and holiday exceptions are decoded from the file's `clndr_data`, so durations and lags are counted in real working hours, the same way P6 counts them.
- **Critical path engine.** The forward and backward passes follow P6's rules for a not-started schedule:
  - FS, SS, FF and SF relationships with lags;
  - the lag calendar option and multiple calendars;
  - "start on or after" and "finish on or before" constraints;
  - the project "must finish by" date;
  - open ends and total float calculated as late finish minus early finish.
- **Activity-ID comparison.** P6 renumbers its internal IDs on every import, so `diffcode` matches activities by Activity ID. That lets you compare a file before and after it has been through P6.

## Limits

- **Progressed schedules** (actual dates), level-of-effort and WBS-summary activities, resource levelling and most other constraint types are not fully modelled. Text edits such as names, codes and WBS names are safe on any file, but recalculation of these schedules should be done in P6.
- **Baselines:** an `.xer` file does not carry them.
- **Final confirmation:** always ask a planner to import the result into P6 and press F9 before formal issue.

## Try it

`samples/sample-villa.xer` is a small made-up project with 20 activities, built for this kit. It is not an export from P6.

```
python xerkit.py cpm samples/sample-villa.xer
python xerkit.py ganttpdf samples/sample-villa.xer villa.pdf "Sample Villa Project"
```

## Licence

MIT © 2026 Syed Mohammed Zakaria. Free to use, share and modify. See [LICENSE](LICENSE).

Part of the **Masar** family of free scheduling tools.
