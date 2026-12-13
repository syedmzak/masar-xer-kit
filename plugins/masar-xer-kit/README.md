# Masar XER Kit

Check, fix, recalculate (F9) and print `.xer` schedule files (the export format of Oracle Primavera P6) without having P6.

Ask Claude in plain language, for example:
- "Check this programme for errors and open ends."
- "Rename A1070 and change its duration to 10 days, then recalculate."
- "Add an activity after the foundations and link it."
- "Compare these two versions by Activity ID."
- "Print me an A3 Gantt of this XER."

What Claude does:
1. Downloads `xerkit.py` from the project's GitHub release on first use and checks its SHA-256 before running it.
2. Works on a copy of your file, never the original.
3. Edits only the fields the fix needs. Every untouched line is written back byte-for-byte, so P6 accepts the file.
4. Validates the file, recalculates dates and float, and checks they match.
5. Compares the result with the original by Activity ID.
6. Gives you a change log for your planner to confirm in P6.

**Proven:** dates and float matched P6 exactly on 7 real construction programmes of 225 to 6,856 activities. A file edited outside P6 imported back into P6 intact.

**Limits:** progressed schedules, level-of-effort activities, resource levelling and most constraint types are not recalculated. Claude says so and hands those back to a planner.

Requires Python 3.8 or later. No other installation.

Full documentation: https://github.com/syedmzak/masar-xer-kit

Not affiliated with Oracle. Primavera and P6 are trademarks of Oracle Corporation. MIT licence, © 2026 Syed Mohammed Zakaria.
