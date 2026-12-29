import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import streamlit as st
from parser import load_faculty_schedules
from booking_system import AppointmentManager, is_college_holiday

st.set_page_config(page_title="AMCEC Faculty Office Hours", layout="wide")

# USN Format: 1AM + YY (2 digits) + PN (EC/AI/EEE/ME) + XXX (3 digits)
USN_PATTERN = re.compile(r"^1AM(\d{2})(EC|AI|EEE|ME)(\d{3})$")

YEAR_SEM_MAP = {
    "1st Year": ["1st Semester", "2nd Semester"],
    "2nd Year": ["3rd Semester", "4th Semester"],
    "3rd Year": ["5th Semester", "6th Semester"],
    "4th Year": ["7th Semester", "8th Semester"],
}

def validate_student_usn(usn: str, booking_date: date, selected_year: str = None):
    clean_usn = usn.strip().upper()
    match = USN_PATTERN.match(clean_usn)
    if not match:
        return False, (
            "Invalid Student USN format. Use 1AMYYPNXXX "
            "(e.g., 1AM23EC005, 1AM24AI012, 1AM25EEE008, 1AM23ME105)."
        )

    yy_str, prog, roll_str = match.groups()
    if roll_str == "000":
        return False, "Invalid Roll Number: 000 is not allowed."

    admission_year = 2000 + int(yy_str)
    graduation_cutoff = date(admission_year + 4, 7, 31)  # Valid up to 4th year (July 31)

    if booking_date.year < admission_year:
        return False, f"Invalid USN year ({admission_year}): Student batch has not started yet."

    if booking_date > graduation_cutoff:
        return False, (
            f"USN {clean_usn} (Batch {admission_year}–{admission_year + 4}) has completed 4th year "
            f"and can no longer book appointments after {graduation_cutoff.isoformat()}."
        )

    if selected_year:
        academic_start_year = booking_date.year if booking_date.month >= 8 else booking_date.year - 1
        current_study_year = academic_start_year - admission_year + 1
        year_map = {1: "1st Year", 2: "2nd Year", 3: "3rd Year", 4: "4th Year"}
        expected_year = year_map.get(current_study_year)
        if expected_year and selected_year != expected_year:
            return False, f"USN {clean_usn} belongs to {expected_year}, not {selected_year}."

    return True, clean_usn

# Use IST (Asia/Kolkata) and keep naive datetime so it matches booking_system.py comparisons
IST = ZoneInfo("Asia/Kolkata")
now_dt = datetime.now(IST).replace(tzinfo=None)
max_booking_date = now_dt.date() + timedelta(days=2)

st.title("AMCEC Faculty Office Hours & Appointment Scheduler")
st.caption(
    f"Actual Date & Time (IST): {now_dt.strftime('%A, %d %B %Y — %H:%M:%S')} | "
    f"Booking Window: Up to {max_booking_date.strftime('%d %b %Y')} (2 Days) | "
    f"Holidays: Sundays, 1st & 3rd Saturdays"
)

records = load_faculty_schedules([
    "faculty_schedule(ECE department).xlsx",
    "faculty_schedule(AIML department).xlsx",
    "faculty_schedule(EEE department).xlsx",
    "faculty_schedule(ME department).xlsx",
])
manager = AppointmentManager(records)
all_faculty = sorted({r["faculty_name"] for r in records})

tab_student, tab_teacher = st.tabs(["Student Booking", "Teacher Edit & Cancel"])

with tab_student:
    col1, col2, col3 = st.columns(3)
    with col1:
        chosen_date = st.date_input(
            "Consultation Date (Within 2 Days)",
            value=now_dt.date(),
            min_value=now_dt.date(),
            max_value=max_booking_date,
            key="stu_date"
        )
    with col2:
        depts = ["All"] + sorted({r["department"] for r in records})
        chosen_dept = st.selectbox("Department", depts)
    with col3:
        faculty_filter = st.text_input("Search Faculty Name")

    # Extra safeguards: enforce today <= chosen_date <= today + 2 days
    if chosen_date < now_dt.date():
        st.error("Past dates cannot be booked.")
        st.stop()
    if chosen_date > max_booking_date:
        st.error(f"Appointments can only be booked within 2 days (up to {max_booking_date.isoformat()}).")
        st.stop()

    dept_arg = None if chosen_dept == "All" else chosen_dept
    available, holiday_notice = manager.get_available_slots(chosen_date, department=dept_arg, faculty_query=faculty_filter)

    if holiday_notice:
        st.warning(f"College Closed on {chosen_date.isoformat()}: {holiday_notice}")
    else:
        st.subheader(f"Faculty Slots on {chosen_date.isoformat()} ({chosen_date.strftime('%A')})")
        if available:
            st.dataframe(available, use_container_width=True)
        else:
            st.info("No matching free slots found.")

        st.divider()
        st.subheader("Book Consultation Slot")
        faculty_options = sorted({s["faculty_name"] for s in available}) or all_faculty
        with st.form("booking_form"):
            f_name = st.selectbox("Faculty", faculty_options)
            s_name = st.text_input("Student Name")
            s_usn = st.text_input("Student USN (Format: 1AMYYPNXXX, e.g., 1AM23EC005)")

            col_yr, col_sem = st.columns(2)
            with col_yr:
                s_year = st.selectbox("Year (Up to 4th Year)", list(YEAR_SEM_MAP.keys()))
            with col_sem:
                s_semester = st.selectbox(
                    "Semester",
                    [
                        "1st Semester", "2nd Semester",
                        "3rd Semester", "4th Semester",
                        "5th Semester", "6th Semester",
                        "7th Semester", "8th Semester",
                    ],
                )

            start_str = st.text_input("Start Time (24h HH:MM)", value="10:15")
            duration = st.number_input("Duration (minutes)", min_value=5, max_value=60, value=15, step=5)
            topic = st.text_input("Consultation Topic", value="Academic Guidance")
            submitted = st.form_submit_button("Confirm Appointment")

        if submitted:
            if not s_name.strip():
                st.error("Please enter your Student Name.")
            elif s_semester not in YEAR_SEM_MAP[s_year]:
                st.error(
                    f"{s_semester} does not match {s_year}. "
                    f"Please select {', '.join(YEAR_SEM_MAP[s_year])}."
                )
            else:
                usn_ok, usn_result = validate_student_usn(s_usn, chosen_date, selected_year=s_year)
                if not usn_ok:
                    st.error(usn_result)
                else:
                    ok, msg, appt = manager.book_appointment(
                        student_name=s_name.strip(),
                        student_usn=usn_result,
                        faculty_name=f_name,
                        target_date=chosen_date,
                        start_hh_mm=start_str,
                        duration_minutes=int(duration),
                        topic=f"[{s_year} - {s_semester}] {topic.strip()}",
                        now_dt=now_dt,
                    )
                    if ok:
                        st.success(
                            f"{msg} | ID: {appt['booking_id']} | Cabin: {appt['room_no']} | "
                            f"{appt['date']} {appt['start_time']}-{appt['end_time']}"
                        )
                    else:
                        st.error(msg)

with tab_teacher:
    st.subheader("Teacher Controls: Emergency Meeting, Leave & Cancellations")
    action_type = st.radio(
        "Select Action",
        ["Block Emergency Meeting (Cancel Overlapping)", "Mark Full-Day Holiday / Leave (Cancel All)", "Cancel Single Appointment"],
    )

    if action_type == "Block Emergency Meeting (Cancel Overlapping)":
        with st.form("emergency_form"):
            t_name = st.selectbox("Faculty Name", all_faculty, key="em_fac")
            t_date = st.date_input("Date", value=now_dt.date(), min_value=now_dt.date(), key="em_date")
            e_start = st.text_input("Meeting Start (24h HH:MM)", value="10:00")
            e_end = st.text_input("Meeting End (24h HH:MM)", value="11:30")
            e_reason = st.text_input("Reason", value="Emergency Department Meeting")
            submit_em = st.form_submit_button("Block Time & Cancel Overlapping")
        if submit_em:
            ok, msg, cancelled = manager.block_emergency_meeting(t_name, t_date, e_start, e_end, e_reason, now_dt=now_dt)
            if ok:
                st.toast(msg, icon="✅")
            else:
                st.toast(msg, icon="❌")
            if cancelled:
                st.toast(f"Cancelled Appointments: {cancelled}", icon="❎")

    elif action_type == "Mark Full-Day Holiday / Leave (Cancel All)":
        with st.form("leave_form"):
            t_name = st.selectbox("Faculty Name", all_faculty, key="lv_fac")
            t_date = st.date_input("Leave Date", value=now_dt.date(), min_value=now_dt.date(), key="lv_date")
            lv_reason = st.text_input("Reason", value="Personal Leave")
            submit_lv = st.form_submit_button("Mark Leave & Cancel All Appointments")
        if submit_lv:
            ok, msg, cancelled = manager.mark_faculty_holiday(t_name, t_date, lv_reason, now_dt=now_dt)
            st.success(msg)
            if cancelled:
                st.write("Cancelled Appointments:", cancelled)

    else:
        confirmed_ids = [b["booking_id"] for b in manager.bookings if b["status"] == "CONFIRMED"]
        if not confirmed_ids:
            st.info("No confirmed appointments to cancel.")
        else:
            with st.form("cancel_one_form"):
                selected_id = st.selectbox("Appointment ID", confirmed_ids)
                c_reason = st.text_input("Cancellation Reason", value="Faculty unavailable")
                submit_c = st.form_submit_button("Cancel Appointment")
            if submit_c:
                ok, msg = manager.cancel_appointment_by_id(selected_id, c_reason)
                st.success(msg) if ok else st.error(msg)

    st.divider()
    st.subheader("All Appointments (Confirmed & Cancelled)")
    st.dataframe(manager.bookings, use_container_width=True)