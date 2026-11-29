from pathlib import Path

from backend.models import Exam, Project, Question, Template, numbered_questions
from backend.store import Store


def test_create_reopen_and_reorder(tmp_path: Path) -> None:
    path = tmp_path / 'test.sqlite3'
    store = Store(path)
    first = Question(title='First')
    second = Question(title='Second', number='1')
    project = Project(exam=Exam(name='Sample', questions=[first, second]), template=Template(columns=3))
    store.save('exams', project.exam.id, project)
    reopened = Store(path)
    assert reopened.get('exams', project.exam.id, Project) == project
    assert numbered_questions(project.exam) == [('2', first), ('1', second)]
    project.exam.questions = [second, first]
    reopened.save('exams', project.exam.id, project)
    assert reopened.list('exams', Project)[0].exam.questions == [second, first]
    assert numbered_questions(project.exam) == [('1', second), ('2', first)]
    assert reopened.remove('exams', project.exam.id)
    assert reopened.get('exams', project.exam.id, Project) is None