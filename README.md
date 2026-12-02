# Medical-project
CSCI 4150 project

## Desktop app for Windows

Open `MedicalArrangement.exe` next to your local `config.json`, or run
`python desktop.py` from the project directory. The executable includes the
default roster. Put `data/doctors.csv` next to the executable to override it,
or use `--doctors path/to/roster.csv`.

The chat can suggest a department, offer appointment help and filter the
schedule after the patient asks to book or accepts the offer. Sent messages
appear immediately, while the assistant is replying. If a request fails,
click **Retry** to resend it without duplicating your message; a draft for
your next message is preserved.

The schedule is a weekly grid for the next 14 calendar days. Columns show
weekdays and dates; rows show 30-minute times. Use **Next 7 days** and
**Previous 7 days** to switch pages. A **✓** means available, **×** means
booked, and **—** means the selected doctor is off duty or the time has
already passed. Off-duty cells cannot be booked; they are different from
booked cells. The sample CSV defines each doctor's working days and hours.
When several doctors share a
time, numbers show how many are available or booked. Filter by doctor for
an individual schedule. Scroll to see more times; on smaller windows the
grid also scrolls horizontally. Arrow keys move selection, and Enter opens it.

Double-click an available cell or select it and click **Select time**.
If several doctors are available, choose one before opening the booking form.
You can book directly without chatting or waiting for an assistant reply.
Name, age and gender are required. The description is optional. Booking
details stay in the local `appointments.sqlite3` alongside the executable
and are separate from the messages sent to OpenAI.

To build the executable on Windows, install PyInstaller in your Python
environment and run these commands from the project directory.

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --name MedicalArrangement --add-data "${PWD}/data/doctors.csv:data" --distpath . --workpath .desktop-build --specpath .desktop-build desktop.py
```

## Terminal app

Run `python cli.py` after creating `config.json` from `config.example.json`.

The terminal offers booking after a preliminary assessment. Type `yes` to
choose a doctor and time, or use `/book` to open scheduling directly. The
terminal asks for confirmation before creating the appointment.

The default roster is `data/doctors.csv`. To use another roster, run
`python cli.py --doctors path/to/roster.csv`. A minimal CSV looks like this:

```csv
id,name,weekdays,start,end
d1,Dr. Ethan Lin,1|3|5,09:00,12:00
```

Weekdays run from 1 (Monday) to 7 (Sunday). Each row defines a recurring,
same-day shift with half-hour boundaries. Use the same stable doctor ID on
multiple rows for that doctor's shifts. If `id` is omitted, the doctor name
serves as the ID. An optional `department` column is displayed during selection.

Each fictional doctor works five days per week, eight working hours per
day, with a one-hour meal break. Rest days and early/late shifts are staggered.
The weekly pattern repeats; dates are generated from the computer's local
date. Restart the desktop app after editing the CSV.

| Doctor | Working days | Daily working hours |
| --- | --- | --- |
| Dr. Ethan Lin | Mon–Fri | 08:00–12:00, 13:00–17:00 |
| Dr. Anna Chen | Tue–Sat | 09:00–13:00, 14:00–18:00 |
| Dr. Marcus Zhou | Mon, Tue, Thu, Fri, Sun | 08:00–12:00, 13:00–17:00 |
| Dr. Claire Xu | Mon, Tue, Wed, Sat, Sun | 09:00–13:00, 14:00–18:00 |
| Dr. Henry Li | Mon, Wed, Thu, Sat, Sun | 08:00–12:00, 13:00–17:00 |
| Dr. Grace Wu | Wed–Sun | 10:00–14:00, 15:00–19:00 |

The grid follows these shifts: rest days, meal breaks and times outside duty
hours are unavailable. There are doctors on duty every day, but individual
departments can have rest days. Existing reservations are kept when the roster
changes; an old reservation outside the new shifts will not appear as a new
bookable grid time.

Older databases using `doctor` and `slot` columns are automatically migrated
to the current appointment format. A `.legacy-backup.sqlite3` copy and the
original legacy tables are retained, and existing reservations stay booked.

Scheduling shows future 30-minute slots from today through 20 days from
today, using the computer's local time. Reservations persist in
`appointments.sqlite3` and are shared by CLI sessions using that database.
The database stores the doctor ID, start time and confirmation number.
