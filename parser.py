import re
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook


def _parse_time_range(value):
    """
    Convert a timetable cell such as '09:15AM - 10:10AM' or
    '2:55-4:45PM' into ('09:15', '10:10').

    If only the end time includes AM/PM, that period is applied to
    the start time as well.
    """
    if value is None:
        return None

    text = str(value).strip().upper().replace(" ", "")
    if not text:
        return None

    # Normalize common dash characters.
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    match = re.fullmatch(
        r"(\d{1,2}(?::\d{2})?)(AM|PM)?-(\d{1,2}(?::\d{2})?)(AM|PM)",
        text,
    )
    if not match:
        raise ValueError(f"Unrecognized time range: {value!r}")

    start_text, start_period, end_text, end_period = match.groups()
    if start_period is None:
        start_period = end_period

    def to_24_hour(time_text, period):
        if ":" not in time_text:
            time_text += ":00"
        parsed = datetime.strptime(time_text + period, "%I:%M%p")
        return parsed.strftime("%H:%M")

    return to_24_hour(start_text, start_period), to_24_hour(end_text, end_period)


def load_faculty_schedules(excel_files):
    """
    Read one or more faculty timetable workbooks.

    Expected workbook layout:
      - One worksheet per day (MONDAY, TUESDAY, etc.)
      - Columns: ROOM NO, FACULTY NAME, SLOT 1, SLOT 2, ...

    Returns records in the format required by AppointmentManager.
    """
    records = []

    for filename in excel_files:
        path = Path(filename)
        if not path.exists():
            raise FileNotFoundError(
                f"Timetable file not found: {path.resolve()}"
            )

        department_match = re.search(
            r"\((.*?)\s+department\)", path.stem, flags=re.IGNORECASE
        )
        if department_match:
            department = department_match.group(1).strip().upper()
        else:
            department = path.stem.upper()

        workbook = load_workbook(path, data_only=True, read_only=True)

        try:
            for worksheet in workbook.worksheets:
                day = worksheet.title.strip().upper()

                # Ignore sheets that are not weekdays/Saturday.
                if day not in {
                    "MONDAY", "TUESDAY", "WEDNESDAY",
                    "THURSDAY", "FRIDAY", "SATURDAY"
                }:
                    continue

                rows = worksheet.iter_rows(values_only=True)
                header = next(rows, None)
                if not header:
                    continue

                normalized_headers = [
                    str(cell).strip().upper() if cell is not None else ""
                    for cell in header
                ]

                try:
                    room_index = normalized_headers.index("ROOM NO")
                    faculty_index = normalized_headers.index("FACULTY NAME")
                except ValueError as exc:
                    raise ValueError(
                        f"Sheet '{worksheet.title}' in '{path.name}' must "
                        "contain ROOM NO and FACULTY NAME columns."
                    ) from exc

                slot_indices = [
                    i for i, heading in enumerate(normalized_headers)
                    if heading.startswith("SLOT")
                ]

                for row_number, row in enumerate(rows, start=2):
                    room = row[room_index] if room_index < len(row) else None
                    faculty = (
                        row[faculty_index]
                        if faculty_index < len(row) else None
                    )

                    if faculty is None or not str(faculty).strip():
                        continue

                    for slot_index in slot_indices:
                        if slot_index >= len(row):
                            continue

                        cell_value = row[slot_index]
                        if cell_value is None or not str(cell_value).strip():
                            continue

                        try:
                            start_time, end_time = _parse_time_range(cell_value)
                        except ValueError as exc:
                            raise ValueError(
                                f"{path.name}, sheet {worksheet.title}, "
                                f"row {row_number}, column "
                                f"{normalized_headers[slot_index]}: {exc}"
                            ) from exc

                        records.append({
                            "day": day,
                            "department": department,
                            "faculty_name": str(faculty).strip(),
                            "room_no": str(room).strip() if room is not None else "",
                            "start_time": start_time,
                            "end_time": end_time,
                        })
        finally:
            workbook.close()

    if not records:
        raise ValueError(
            "No timetable records were found. Check the Excel sheet layout."
        )

    return records
