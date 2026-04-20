from app.negotiation_engine.pipelines.elicitation.filters import completeness_gate, enforce_one_question


def test_enforce_one_question_strips_second_question():
    context = {"agent_response": "What activity are you looking for? Where are you based?"}
    result = enforce_one_question(context)
    assert result["agent_response"].count("?") == 1


def test_enforce_one_question_single_question_unchanged():
    context = {"agent_response": "What activity are you looking for?"}
    result = enforce_one_question(context)
    assert result["agent_response"] == "What activity are you looking for?"


def test_completeness_gate_blocks_below_threshold():
    context = {"completeness_score": 0.55, "stage": "confirm"}
    result = completeness_gate(context)
    assert result.get("halt") is True


def test_completeness_gate_passes_at_threshold():
    context = {"completeness_score": 0.70, "stage": "confirm"}
    result = completeness_gate(context)
    assert result.get("halt") is not True
