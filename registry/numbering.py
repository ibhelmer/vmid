"""UCNCloud standard v1.1 – YYUUHGGNN."""
CATEGORIES = {
    0: ("SYSTEM", "Systeminfrastruktur"),
    1: ("TEMPLATE", "Templates"),
    2: ("MGMT", "Administration"),
    3: ("MON", "Monitorering"),
    4: ("SEC", "Sikkerhedssystemer"),
    10: ("ITT", "IT-teknolog"),
    11: ("CYB", "Cybersikkerhed"),
    12: ("DM", "Datamatiker"),
    13: ("PSI", "Professionsbachelor i it-sikkerhed"),
    14: ("MMD", "Multimediedesigner"),
    15: ("PSU", "Softwareudvikling"),
    20: ("FOU", "Forskning og udvikling"),
    21: ("AI", "AI Lab"),
    30: ("STAFF", "Medarbejdere"),
    40: ("LAB", "Laboratorier"),
    50: ("EXT", "Eksterne samarbejdspartnere"),
    90: ("TEST", "Test"),
    91: ("TEMP", "Midlertidige VM'er"),
    99: ("OTHER", "Øvrige"),
}
TEACHING = frozenset(range(10, 16))
CATEGORY_CHOICES = [(k, f"{k:02d} – {abbr}: {label}") for k, (abbr, label) in CATEGORIES.items()]
def make_vmid(year, education, class_no, group_no, serial):
    if (not 2026 <= year <= 2099 or education not in CATEGORIES or
        not 0 <= class_no <= 9 or not 0 <= group_no <= 99 or
        not 1 <= serial <= 99 or (class_no == 0 and group_no != 0)):
        raise ValueError("Ugyldig VMID-kombination")
    return (year % 100)*10_000_000 + education*100_000 + class_no*10_000 + group_no*100 + serial
def category_short(code):
    return CATEGORIES[code][0]
