from collections.abc import Iterable
from operator import eq, ge, gt, le, lt, ne

from .models import Comparison, Model, Question

COMPARISONS = {'==': eq, '!=': ne, '>': gt, '>=': ge, '<': lt, '<=': le}


class ScoringResult(Model):
    score: float
    matched_rule_index: int | None = None
    status: str | None = None
    message: str | None = None


def compare(actual: int | bool, operator: Comparison, expected: int | bool) -> bool:
    return COMPARISONS[operator](actual, expected)


def evaluate(question: Question, selections: Iterable[str]) -> ScoringResult | None:
    if question.kind == 'single_choice':
        if question.answer_key is None:
            return ScoringResult(score=0, status='configuration_error',
                                 message='Configure a correct answer before scoring this question.')
        correct_option = question.answer_key.correct_option_id
        if question.option_ids:
            selected_ids = set(selections)
            return ScoringResult(score=question.score if selected_ids == {correct_option} else 0)
        # Legacy questions identify options by label until stable IDs are assigned.
        return ScoringResult(score=question.score if set(selections) == {correct_option} else 0)
    policy = question.scoring
    if policy is None:
        return None
    selected = set(selections)
    correct = set(policy.correct_options)
    variables = {
        'correct_selected_count': len(selected & correct),
        'incorrect_selected_count': len(selected - correct),
        'correct_option_count': len(correct),
        'selected_option_count': len(selected),
        'is_exact_match': selected == correct,
        'is_blank': not selected,
    }
    for index, rule in enumerate(policy.rules):
        if all(compare(variables[condition.variable], condition.operator, condition.value)
               for condition in rule.conditions):
            return ScoringResult(score=rule.score, matched_rule_index=index)
    return ScoringResult(score=policy.default_score)