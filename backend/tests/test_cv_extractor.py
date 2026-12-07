"""CV extractor: branch and CGPA detection on tricky layouts."""
import pytest

from app.cv_extractor import detect_branch, detect_cgpa, get_cv_bonus

CASES = [
    ("cgpa and percentages on one line",
     "education\nb.tech in computer science, nit x\ncgpa: 8.7 | 12th: 91% | 10th: 94%\nprojects\n",
     "CS_IT", 8.7),
    ("4.0 scale GPA is not read as /10",
     "education\nbachelor of technology in computer science\ngpa: 3.8/4.0\nprojects\n",
     "CS_IT", None),
    ("plain 3.8 is not a CGPA",
     "education\nbachelor of technology in computer science\ngpa: 3.8\nprojects\n",
     "CS_IT", None),
    ("CPI on its own line",
     "education\nb.tech electronics and communication engineering\nnit silchar 2021-2025\ncpi: 8.12\nskills\n",
     "ECE_EE", 8.12),
    ("percentage only gives no CGPA",
     "education\nb.tech mechanical engineering\n78.5%\nprojects",
     "MECHANICAL", None),
    ("CGPA then GATE line",
     "education\nb.tech computer science cgpa 7.9/10\ngate cs 2026 score 610\nprojects",
     "CS_IT", 7.9),
    ("M.Tech listed first, B.Tech is used",
     "education\nm.tech cse nit x cgpa 9.1\nb.tech ece cgpa 7.6\n",
     "ECE_EE", 7.6),
    ("dual degree",
     "education\nb.tech + m.tech dual degree computer science cgpa 8.8",
     "CS_IT", 8.8),
    ("cgpa of 8.4 out of 10",
     "education\nb.tech computer science\ncgpa of 8.4 out of 10\nprojects",
     "CS_IT", 8.4),
    ("cgpa in brackets",
     "education\nb.tech computer science\ncgpa (8.4/10)\nprojects",
     "CS_IT", 8.4),
    ("cgpa written as a percent is rejected",
     "education\nb.tech computer science\ncgpa 8.5%\nprojects",
     "CS_IT", None),
    ("GATE x/10 cell is not the CGPA",
     "education\nb.tech computer science\n8.1/10 | gate score 7/10\nprojects",
     "CS_IT", 8.1),
    ("'come in' is not a degree",
     "we come in contact\nb.tech computer science\ncgpa 8.0\nprojects",
     "CS_IT", 8.0),
    ("'maybe in' is not a degree",
     "education\nmaybe in 2024 i will join\nb.tech cse cgpa 7.5\nprojects",
     "CS_IT", 7.5),
]


@pytest.mark.parametrize("name,text,branch,cgpa", CASES,
                         ids=[c[0] for c in CASES])
def test_branch_and_cgpa(name, text, branch, cgpa):
    assert detect_branch(text)[0] == branch
    assert detect_cgpa(text)[0] == cgpa


def test_empty_text_gives_nothing():
    assert detect_branch("")[0] == "OTHER"
    assert detect_cgpa("")[0] is None


def test_bonus_needs_confirmation_and_opt_in():
    s = {"btech_branch": "CS_IT", "btech_cgpa": 9.0}
    assert get_cv_bonus({**s, "cv_confirmed": False}) == 0
    assert get_cv_bonus({**s, "cv_confirmed": True,
                         "use_cv_in_recommendations": False}) == 0
    assert get_cv_bonus({**s, "cv_confirmed": True}) != 0


def test_bonus_with_missing_cgpa_does_not_crash():
    s = {"btech_branch": "CS_IT", "btech_cgpa": None, "cv_confirmed": True}
    assert isinstance(get_cv_bonus(s), int)
