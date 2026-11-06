import json

from ian.providers.chatgpt import protocol as cg
from ian.providers.claude import protocol as cl
from ian.providers.gemini import protocol as gm


def test_chatgpt_models_skip_hidden_and_map_tools_and_efforts():
    data = {"default_model_slug": "gpt-6", "models": [
        {"slug": "gpt-6-thinking", "title": "GPT-6", "reasoning_type": "reasoning",
         "thinking_efforts": [{"thinking_effort": "standard"}, {"thinking_effort": "extended"}],
         "enabled_tools": ["tools", "search", "canvas", "image_gen_tool_enabled"]},
        {"slug": "secret", "title": "x", "tags": ["hidden"]}]}
    default, models = cg.parse_models(data)
    assert default == "gpt-6" and [m.id for m in models] == ["gpt-6-thinking"]
    assert models[0].reasoning == ("standard", "extended")
    assert models[0].tools == ("web_search", "canvas", "image_generation")


def test_chatgpt_gizmos_found_at_any_depth():
    items = [{"resource": {"gizmo": {"id": "g-1", "display": {"name": "Logo"}}}},
             {"gizmo": {"gizmo": {"id": "g-p-2", "display": {"name": "Proj"}}}}, {"x": 1}]
    got = cg.parse_gizmos(items, "gpt")
    assert [(g.id, g.name) for g in got] == [("g-1", "Logo"), ("g-p-2", "Proj")]


def test_claude_bootstrap_models_reasoning_and_inactive():
    data = {"account": {"settings": {"enabled_web_search": True}, "memberships": [
        {"organization": {"rate_limit_tier": "default_claude_ai",
                          "claude_ai_bootstrap_models_config": [
                              {"model": "a", "name": "A", "paprika_modes": ["extended"]},
                              {"model": "old", "inactive": True},
                              {"model": "o3", "name": "Opus 3", "overflow": True,
                               "paprika_modes": [],
                               "capabilities": {"web_search": False, "mm_pdf": False}}]}}]}}
    plan, models, tools = cl.parse_bootstrap(data)
    assert plan == "default_claude_ai" and tools == ["web_search"]
    assert [m.id for m in models] == ["a", "o3"]
    assert models[0].reasoning == ("off", "extended") and models[1].reasoning == ()
    assert models[1].tools == () and "more-models" in models[1].notes


def test_gemini_user_status_rpc():
    body = [None] * 18
    body[15] = [["id1", "flash", "fast"] + [None] * 8 + ["3.8 Flash", "Ayuda completa"]]
    body[16], body[17] = [], [115]
    part = ["wrb.fr", gm.RPC_USER_STATUS, json.dumps(body)]
    raw = ")]}'\n" + json.dumps([part]) + "\n"
    plan, models = gm.parse_user_status(gm.parse_batch(raw, gm.RPC_USER_STATUS))
    assert plan == "plus"
    assert [(m.id, m.label, m.description, m.number) for m in models] == [
        ("id1", "3.8 Flash", "Ayuda completa", 1)]
    assert gm.account_capacity(gm.parse_batch(raw, gm.RPC_USER_STATUS)) == (4, 12)
    h = gm.model_headers("id1", 3, 4, 12)["x-goog-ext-525001261-jspb"]
    assert '"id1"' in h and h.endswith(",4,null,null,3]")
    assert gm.parse_batch(raw, "other") is None
