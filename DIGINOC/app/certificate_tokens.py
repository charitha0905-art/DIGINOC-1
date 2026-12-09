def _student_verification_token(student_name: str, usn: str, year: str, sequence: int) -> str:
    name_part = "".join(char if char.isalnum() else "-" for char in student_name.upper()).strip("-")
    name_part = "-".join(part for part in name_part.split("-") if part)
    usn_part = "".join(char if char.isalnum() else "-" for char in usn.upper()).strip("-")
    return f"KSSEM-VER-{year}-{name_part}-{usn_part}-{sequence:04d}"
