---
name: masar-xer-kit
description: Check, fix, recalculate and print Primavera P6 .xer schedule files without P6. Use when someone shares an .xer file or asks to rename or add activities, change durations or logic, check a programme, compare two versions, or print a Gantt.
---

# Masar XER Kit

Masar XER Kit lets you work on `.xer` schedule files (the export format of Oracle Primavera P6) when P6 is not available. It is one Python file, `scripts/xerkit.py`, that uses only the Python standard library. Nothing has to be installed.

What it does:
- **Reads and writes losslessly.** Every line you do not change is written back byte-for-byte, so P6 imports the file unchanged except for your edits.
- **Validates** the structure: broken references, duplicate IDs, logic loops, open ends, and name lengths over P6 limits.
- **Recalculates** dates and float with its own critical path (CPM) engine, the equivalent of pressing F9 in P6. It compares the result with the dates stored in the file.
- **Compares** two files by Activity ID, so the comparison still works after the file has been imported into P6 and exported again.
- **Prints** an A3 landscape Gantt PDF with full IDs and names, an M1..Mn timescale and the critical path in red. It can also produce a one-page HTML Gantt.

Not affiliated with Oracle. Primavera and P6 are trademarks of Oracle.

## Before you start

- **Find Python.** Run `python --version`, or `python3`, or `py` on Windows. Python 3.8 or later is needed. If it is missing, tell the user and stop.
- **Locate the script.** It is at `scripts/xerkit.py` next to this file. In the examples below, `XK` stands for its full path.
- **Never edit the user's own file.** Copy it first, for example to `<name>_edit.xer`, and work on the copy.
- **Work where the file lives.** On the user's own computer, keep the work on that computer.

## The standard fix procedure (follow every time)

1. **Inspect.** Run `python XK summary in.xer`, then `python XK validate in.xer`. Run `python XK cpm in.xer` to see whether the stored dates are still valid before you change anything. If `cpm` already reports differences, tell the user first: the file's own dates do not agree with its logic and calendar.
2. **Edit** the copy through the Python API (see below). Change only the fields the fix needs.
3. **Validate the copy.** `validate` must show 0 errors.
4. **Reschedule.** Run this only if a duration, relationship, lag, calendar or constraint changed: `python XK reschedule copy.xer out.xer`. Renames and other text fixes do not need it.
5. **Check the dates.** Run `python XK cpm out.xer`. It must report "NONE - early/late dates and total float all match".
6. **Check the changes.** Run `python XK diffcode original.xer out.xer`. It must list only the intended changes.
7. **Look at the result.** Run `python XK ganttpdf out.xer out.pdf "Project title" "Subtitle"` (or `gantt out.xer out.html`), then open it and check it visually.
8. **Hand over** the file with a change log: Activity ID, field, old value, new value, reason. `x.log` holds this. Tell the user that the planner should import it into P6 and press F9 as the final confirmation.

## Python API (for edits)

```python
import sys; sys.path.insert(0, r'<folder of xerkit.py>'); import xerkit as k
x = k.Xer(r'copy.xer')

t = x.find('TASK', task_code='A1070')[0]          # rows are lists: use x.get / x.set, not t['field']
x.get(t, 'task_name')
x.set(t, 'task_name', 'New name', 'reason')                                    # rename
x.set(t, 'target_drtn_hr_cnt', '104'); x.set(t, 'remain_drtn_hr_cnt', '104')   # duration in HOURS (day_hr_cnt of the calendar, usually 8)

pid = x.get(t, 'proj_id')
x.add_row('TASKPRED', {'task_pred_id': x.next_id('TASKPRED'), 'task_id': succ_task_id, 'pred_task_id': pred_task_id,
                       'proj_id': pid, 'pred_proj_id': pid, 'pred_type': 'PR_FS', 'lag_hr_cnt': '0'})   # new link

# New activity: copy an existing TASK row as a dict, then change task_id (x.next_id('TASK')), task_code,
# task_name, wbs_id, both duration fields, and set guid to '' (P6 creates a new one on import).
new = dict(zip(x.fields('TASK'), list(t[2])))
new.update(task_id=x.next_id('TASK'), task_code='A1075', task_name='New activity', guid='')
x.add_row('TASK', new, after=t)

k.reschedule(x)            # the F9 step (only if logic, durations or calendars changed)
x.save(r'out.xer')
for entry in x.log: print(entry)   # (table, id, field, old, new, note)
```

- Relationship types: `PR_FS`, `PR_SS`, `PR_FF`, `PR_SF`.
- Activity types: `TT_Task`, `TT_Mile` (start milestone), `TT_FinMile` (finish milestone).
- Dates: `YYYY-MM-DD HH:MM`.
- Durations and lags are in hours.

## Limits (say so instead of guessing)

`reschedule` and `cpm` model not-started schedules with these features:
- relationships FS, SS, FF and SF, with lags;
- multiple calendars, holidays and the lag calendar option;
- "start on or after" and "finish on or before" constraints;
- the project "must finish by" date.

They do **not** fully model these. Hand them to a planner with P6:
- progressed schedules (actual dates);
- level-of-effort and WBS-summary activities;
- resource levelling;
- most other constraint types.

An XER also carries no baselines. Text edits such as renames, WBS names and codes are safe on any file. Name limits: activity name 120 characters, Activity ID 40, WBS name 100. `validate` checks them.

## Viewer

`viewer/XER Viewer.html` is a read-only viewer the user can open in Chrome or Edge. They pick an .xer file, and it shows the WBS, activities, dates, float, critical path and Gantt, and can export to CSV. The file is read locally, never uploaded. Offer it when the user wants to look at a programme themselves.

## Try it

`samples/sample-villa.xer` is a small made-up project with 20 activities. Run `python XK cpm samples/sample-villa.xer`, then `ganttpdf` on it, to see the tool work end to end.
