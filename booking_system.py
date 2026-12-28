import json
from datetime import datetime, date, timedelta
from pathlib import Path

BOOKINGS_FILE = Path("appointments.json")
EXCEPTIONS_FILE = Path("faculty_exceptions.json")


def _to_dt(target_date: date, hh_mm: str) -> datetime:
    t = datetime.strptime(hh_mm, "%H:%M").time()
    return datetime.combine(target_date, t)


def _overlaps(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> bool:
    return start_a < end_b and end_a > start_b


def is_college_holiday(target_date: date) -> tuple[bool, str]:
    """
    Returns (True, reason) for Sundays, 1st Saturdays, and 3rd Saturdays.
    """
    weekday = target_date.weekday()  # Monday=0 ... Saturday=5, Sunday=6
    if weekday == 6:
        return True, "Sunday (Weekend Holiday)"
    if weekday == 5:
        occurrence = (target_date.day - 1) // 7 + 1
        if occurrence == 1:
            return True, "1st Saturday Holiday"
        if occurrence == 3:
            return True, "3rd Saturday Holiday"
    return False, ""


class AppointmentManager:
    def __init__(
        self,
        schedule_records: list[dict],
        bookings_path: Path = BOOKINGS_FILE,
        exceptions_path: Path = EXCEPTIONS_FILE,
    ):
        self.schedules = schedule_records
        self.bookings_path = bookings_path
        self.exceptions_path = exceptions_path
        self.bookings: list[dict] = self._load_json(self.bookings_path)
        self.exceptions: list[dict] = self._load_json(self.exceptions_path)

    def _load_json(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def _save_json(self, path: Path, data: list[dict]) -> None:
        with path.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    def get_faculty_exceptions(self, target_date: date, faculty_name: str) -> list[dict]:
        return [
            ex for ex in self.exceptions
            if ex["date"] == target_date.isoformat()
            and ex["faculty_name"].lower() == faculty_name.strip().lower()
        ]

    def get_available_slots(
        self,
        target_date: date,
        department: str | None = None,
        faculty_query: str | None = None,
    ) -> tuple[list[dict], str]:
        """
        Returns (slots_list, holiday_notice). If holiday_notice is non-empty, college is closed.
        """
        holiday, reason = is_college_holiday(target_date)
        if holiday:
            return [], reason

        day_name = target_date.strftime("%A").upper()
        day_slots = [
            s for s in self.schedules
            if s["day"] == day_name
            and (not department or s["department"].lower() == department.lower())
            and (not faculty_query or faculty_query.lower() in s["faculty_name"].lower())
        ]

        results = []
        for slot in day_slots:
            faculty_name = slot["faculty_name"]
            slot_start = _to_dt(target_date, slot["start_time"])
            slot_end = _to_dt(target_date, slot["end_time"])

            # Check teacher-specific full-day leave or emergency meeting blocks
            exs = self.get_faculty_exceptions(target_date, faculty_name)
            full_day_leave = next((e for e in exs if e["type"] == "HOLIDAY"), None)
            if full_day_leave:
                results.append({
                    **slot,
                    "date": target_date.isoformat(),
                    "status": f"UNAVAILABLE ({full_day_leave['reason']})",
                    "booked_intervals": [],
                })
                continue

            blocked_meetings = [
                f"{e['start_time']}-{e['end_time']} ({e['reason']})"
                for e in exs
                if e["type"] == "EMERGENCY"
                and _overlaps(
                    slot_start,
                    slot_end,
                    _to_dt(target_date, e["start_time"]),
                    _to_dt(target_date, e["end_time"]),
                )
            ]

            existing_active = [
                b for b in self.bookings
                if b["status"] == "CONFIRMED"
                and b["date"] == target_date.isoformat()
                and b["faculty_name"].lower() == faculty_name.lower()
                and _overlaps(
                    slot_start,
                    slot_end,
                    _to_dt(target_date, b["start_time"]),
                    _to_dt(target_date, b["end_time"]),
                )
            ]

            status_text = "OPEN"
            if blocked_meetings:
                status_text = f"PARTIAL/BLOCKED: {', '.join(blocked_meetings)}"

            results.append({
                **slot,
                "date": target_date.isoformat(),
                "status": status_text,
                "booked_intervals": [f"{b['start_time']}-{b['end_time']}" for b in existing_active],
            })
        return results, ""

    def book_appointment(
        self,
        student_name: str,
        student_usn: str,
        faculty_name: str,
        target_date: date,
        start_hh_mm: str,
        duration_minutes: int = 15,
        topic: str = "Consultation",
        now_dt: datetime | None = None,
    ) -> tuple[bool, str, dict | None]:
        current_dt = now_dt or datetime.now()

        # 1. Check college holiday (Sundays, 1st & 3rd Saturdays)
        holiday, holiday_reason = is_college_holiday(target_date)
        if holiday:
            return False, f"Cannot book on {target_date.isoformat()}: {holiday_reason}.", None

        try:
            req_start = _to_dt(target_date, start_hh_mm)
        except ValueError:
            return False, "Invalid start time format. Use HH:MM (24-hour, e.g., 10:15 or 14:30).", None

        if duration_minutes <= 0:
            return False, "Duration must be positive.", None

        req_end = req_start + timedelta(minutes=duration_minutes)

        # 2. Prevent booking a past time on the current date
        if target_date == current_dt.date() and req_end <= current_dt:
            return (
                False,
                f"Cannot book past time ({req_end.strftime('%H:%M')}) on {target_date.isoformat()} "
                f"(current time: {current_dt.strftime('%Y-%m-%d %H:%M')}).",
                None,
            )

        # 3. Check teacher exceptions (full-day leave or emergency meeting)
        exs = self.get_faculty_exceptions(target_date, faculty_name)
        for ex in exs:
            if ex["type"] == "HOLIDAY":
                return False, f"{faculty_name} is on leave on {target_date.isoformat()} ({ex['reason']}).", None
            if ex["type"] == "EMERGENCY":
                ex_start = _to_dt(target_date, ex["start_time"])
                ex_end = _to_dt(target_date, ex["end_time"])
                if _overlaps(req_start, req_end, ex_start, ex_end):
                    return (
                        False,
                        f"{faculty_name} is unavailable from {ex['start_time']} to {ex['end_time']} ({ex['reason']}).",
                        None,
                    )

        # 4. Verify slot falls inside the faculty's regular free timetable
        day_name = target_date.strftime("%A").upper()
        matching_faculty_slots = [
            s for s in self.schedules
            if s["day"] == day_name and s["faculty_name"].lower() == faculty_name.strip().lower()
        ]
        if not matching_faculty_slots:
            return False, f"No free slots listed for '{faculty_name}' on {day_name}.", None

        covering_slot = None
        for s in matching_faculty_slots:
            win_start = _to_dt(target_date, s["start_time"])
            win_end = _to_dt(target_date, s["end_time"])
            if req_start >= win_start and req_end <= win_end:
                covering_slot = s
                break

        if not covering_slot:
            valid_windows = ", ".join(f"{s['start_time']}-{s['end_time']}" for s in matching_faculty_slots)
            return False, f"Requested time {start_hh_mm}-{req_end.strftime('%H:%M')} is outside open slots ({valid_windows}).", None

        # 5. Check overlap against CONFIRMED bookings
        for b in self.bookings:
            if (
                b["status"] == "CONFIRMED"
                and b["date"] == target_date.isoformat()
                and b["faculty_name"].lower() == covering_slot["faculty_name"].lower()
            ):
                ex_start = _to_dt(target_date, b["start_time"])
                ex_end = _to_dt(target_date, b["end_time"])
                if _overlaps(req_start, req_end, ex_start, ex_end):
                    return (
                        False,
                        f"Overlap conflict: {covering_slot['faculty_name']} already has a booking from {b['start_time']} to {b['end_time']}.",
                        None,
                    )

        appointment = {
            "booking_id": f"APT-{len(self.bookings) + 1:04d}",
            "created_at": current_dt.isoformat(timespec="seconds"),
            "date": target_date.isoformat(),
            "day": day_name,
            "department": covering_slot["department"],
            "faculty_name": covering_slot["faculty_name"],
            "room_no": covering_slot["room_no"],
            "start_time": req_start.strftime("%H:%M"),
            "end_time": req_end.strftime("%H:%M"),
            "duration_minutes": duration_minutes,
            "student_name": student_name.strip(),
            "student_usn": student_usn.strip().upper(),
            "topic": topic.strip(),
            "status": "CONFIRMED",
            "cancel_reason": "",
        }

        self.bookings.append(appointment)
        self._save_json(self.bookings_path, self.bookings)
        return True, "Appointment confirmed without overlap.", appointment

    # ---------- TEACHER EDIT / EMERGENCY / HOLIDAY CONTROLS ----------

    def mark_faculty_holiday(
        self,
        faculty_name: str,
        target_date: date,
        reason: str = "Teacher on Leave / Holiday",
        now_dt: datetime | None = None,
    ) -> tuple[bool, str, list[dict]]:
        """Marks a teacher as on leave for the entire day and cancels all confirmed appointments that day."""
        current_dt = now_dt or datetime.now()
        self.exceptions.append({
            "exception_id": f"EXC-{len(self.exceptions) + 1:04d}",
            "created_at": current_dt.isoformat(timespec="seconds"),
            "faculty_name": faculty_name.strip(),
            "date": target_date.isoformat(),
            "type": "HOLIDAY",
            "start_time": "00:00",
            "end_time": "23:59",
            "reason": reason.strip(),
        })
        self._save_json(self.exceptions_path, self.exceptions)

        cancelled = []
        for b in self.bookings:
            if (
                b["status"] == "CONFIRMED"
                and b["date"] == target_date.isoformat()
                and b["faculty_name"].lower() == faculty_name.strip().lower()
            ):
                b["status"] = "CANCELLED"
                b["cancel_reason"] = f"Faculty Holiday/Leave: {reason.strip()}"
                cancelled.append(b)

        self._save_json(self.bookings_path, self.bookings)
        return True, f"Marked {faculty_name} on leave for {target_date.isoformat()}. Cancelled {len(cancelled)} appointment(s).", cancelled

    def block_emergency_meeting(
        self,
        faculty_name: str,
        target_date: date,
        start_hh_mm: str,
        end_hh_mm: str,
        reason: str = "Emergency Department Meeting",
        now_dt: datetime | None = None,
    ) -> tuple[bool, str, list[dict]]:
        """Blocks a specific time range for an emergency meeting and cancels overlapping appointments."""
        current_dt = now_dt or datetime.now()
        try:
            blk_start = _to_dt(target_date, start_hh_mm)
            blk_end = _to_dt(target_date, end_hh_mm)
        except ValueError:
            return False, "Invalid time format. Use HH:MM (24-hour).", []

        if blk_end <= blk_start:
            return False, "End time must be after start time.", []

        self.exceptions.append({
            "exception_id": f"EXC-{len(self.exceptions) + 1:04d}",
            "created_at": current_dt.isoformat(timespec="seconds"),
            "faculty_name": faculty_name.strip(),
            "date": target_date.isoformat(),
            "type": "EMERGENCY",
            "start_time": start_hh_mm,
            "end_time": end_hh_mm,
            "reason": reason.strip(),
        })
        self._save_json(self.exceptions_path, self.exceptions)

        cancelled = []
        for b in self.bookings:
            if (
                b["status"] == "CONFIRMED"
                and b["date"] == target_date.isoformat()
                and b["faculty_name"].lower() == faculty_name.strip().lower()
            ):
                if _overlaps(blk_start, blk_end, _to_dt(target_date, b["start_time"]), _to_dt(target_date, b["end_time"])):
                    b["status"] = "CANCELLED"
                    b["cancel_reason"] = f"Emergency Meeting ({start_hh_mm}-{end_hh_mm}): {reason.strip()}"
                    cancelled.append(b)

        self._save_json(self.bookings_path, self.bookings)
        return (
            True,
            f"Blocked {start_hh_mm}-{end_hh_mm} for {faculty_name}. Cancelled {len(cancelled)} overlapping appointment(s).",
            cancelled,
        )

    def cancel_appointment_by_id(self, booking_id: str, reason: str = "Cancelled by Faculty") -> tuple[bool, str]:
        for b in self.bookings:
            if b["booking_id"].upper() == booking_id.strip().upper():
                if b["status"] == "CANCELLED":
                    return False, f"Appointment {booking_id} is already cancelled."
                b["status"] = "CANCELLED"
                b["cancel_reason"] = reason.strip()
                self._save_json(self.bookings_path, self.bookings)
                return True, f"Appointment {booking_id} cancelled."
        return False, f"Appointment {booking_id} not found."
