"""Shared subject and faculty allocations displayed to every student."""

SUBJECT_FACULTY_ALLOCATIONS = (
    ("BCS501", "Software Engineering & Project Management", "Mrs. Vyshnavi V J"),
    ("BCS502", "Computer Networks", "Mrs. Sushmitha Suresh"),
    ("BCS502", "Computer Networks Laboratory", "Mrs. Sushmitha Suresh & Mrs. Mamatha R"),
    ("BCS503", "Theory of Computation", "Mrs. Archana N"),
    ("BCSL504", "Web Technology Lab", "Mrs. Dakshayini G R & Mrs. Archana N"),
    ("BCS515C", "Unix System Programming", "Mrs. Mamatha R"),
    ("BCS586", "Mini Project", "Mrs. Nita Meshram & Mrs. Meena G"),
    ("BRMK557", "Research Methodology and IPR", "Mrs. Meena G"),
    ("BESK508", "Environmental Studies", "Ms. S Yasaswini"),
    ("BNSK559", "National Service Scheme", "Mrs. Bindu K P"),
    ("BPEK559", "Physical Education (PE) (Sports and Athletics)", "Mrs. Kavitha K S"),
    ("—", "Skill Lab", "Mr. Hanumanth Reddy (Pygenicare)"),
)


def subjects_for_faculty(faculty_name: str) -> tuple[tuple[str, str], ...]:
    """Return the ordered subject codes and names assigned to one faculty member."""
    return tuple(
        (code, subject_name)
        for code, subject_name, faculty_names in SUBJECT_FACULTY_ALLOCATIONS
        if faculty_name in faculty_names.split(" & ")
    )
