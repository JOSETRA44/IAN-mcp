import pytest

from ian.domain.models import AskRequest
from ian.providers.chatgpt import protocol as p


def _node(mid, parent, role, parts, ctype="text", status="finished_successfully", meta=None,
          recipient="all", channel=None):
    return mid, {"id": mid, "parent": parent, "message": {
        "id": mid, "author": {"role": role}, "status": status, "metadata": meta or {},
        "recipient": recipient, "channel": channel,
        "content": {"content_type": ctype, "parts": parts}}}


def _conv(*nodes, current):
    return {"mapping": dict(nodes), "current_node": current}


ROOT = ("root", {"id": "root", "parent": None, "message": None})


def test_turn_after_finds_our_prompt_and_answer():
    c = _conv(ROOT, _node("u1", "root", "user", ["Recuerda 73914. Responde OK"]),
              _node("a1", "u1", "assistant", ["OK"]), current="a1")
    t = p.turn_after(c, "Recuerda 73914. Responde OK", set())
    assert t.user_id == "u1" and t.text == "OK" and t.complete


def test_known_user_messages_are_skipped_on_continuation():
    c = _conv(ROOT, _node("u1", "root", "user", ["hola"]), _node("a1", "u1", "assistant", ["1"]),
              _node("u2", "a1", "user", ["hola"]), _node("a2", "u2", "assistant", ["2"]),
              current="a2")
    t = p.turn_after(c, "hola", {"u1"})
    assert t.user_id == "u2" and t.text == "2"


def test_incomplete_while_generating():
    c = _conv(ROOT, _node("u1", "root", "user", ["q"]),
              _node("a1", "u1", "assistant", ["par"], status="in_progress"), current="a1")
    assert not p.turn_after(c, "q", set()).complete


def test_not_complete_before_any_answer():
    c = _conv(ROOT, _node("u1", "root", "user", ["q"]), current="u1")
    t = p.turn_after(c, "q", set())
    assert t.user_id == "u1" and not t.complete


def test_generated_images_are_collected():
    img = {"content_type": "image_asset_pointer", "asset_pointer": "sediment://file_abc"}
    old = {"content_type": "image_asset_pointer", "asset_pointer": "file-service://file-XYZ"}
    c = _conv(ROOT, _node("u1", "root", "user", ["dibuja un gato"]),
              _node("t1", "u1", "tool", [img, old], ctype="multimodal_text"),
              _node("a1", "t1", "assistant", ["Aquí está."]), current="a1")
    t = p.turn_after(c, "dibuja un gato", set())
    assert t.image_file_ids == ["file_abc", "file-XYZ"] and t.text == "Aquí está." and t.complete


def test_prompt_matching_ignores_whitespace_and_unrelated_turns():
    c = _conv(ROOT, _node("u1", "root", "user", ["otra cosa"]), current="u1")
    assert p.turn_after(c, "hola", set()).user_id is None
    c2 = _conv(ROOT, _node("u1", "root", "user", ["Línea  uno\nlínea dos"]), current="u1")
    assert p.turn_after(c2, "Línea uno línea dos", set()).user_id == "u1"


def test_intermediate_steps_do_not_complete_the_turn():
    """Live shape 2026-11-05: reasoning recap -> memory tool call -> tool result -> final."""
    steps = [ROOT, _node("u1", "root", "user", ["Recuerda TEJO. Responde OK"]),
             _node("r1", "u1", "assistant", [], ctype="reasoning_recap")]
    c = _conv(*steps, current="r1")
    assert not p.turn_after(c, "Recuerda TEJO. Responde OK", set()).complete
    steps += [_node("b1", "r1", "assistant", [], ctype="code", recipient="bio",
                    channel="commentary"),
              _node("t1", "b1", "tool", ["Model set context updated."], recipient="assistant",
                    channel="commentary")]
    c = _conv(*steps, current="t1")
    assert not p.turn_after(c, "Recuerda TEJO. Responde OK", set()).complete
    steps.append(_node("f1", "t1", "assistant", ["OK"], channel="final"))
    t = p.turn_after(_conv(*steps, current="f1"), "Recuerda TEJO. Responde OK", set())
    assert t.complete and t.text == "OK"


def test_clean_text_strips_citation_and_ui_markup():
    raw = 'Fecha <text color="secondary" size="xs">Actualizado</text>. <Cite ref="t1"/>'
    assert p.clean_text(raw) == "Fecha Actualizado."
    drafted = ('Mejorada:\n<WritingBlock id="58321" variant="chat_message">'
               'Sii, mañana puedo.</WritingBlock>')
    assert p.clean_text(drafted) == "Mejorada:\nSii, mañana puedo."
    assert p.looks_like_conversation_id("6aed5987-3f30-83e9-b858-e065a66c6f10")
    assert not p.looks_like_conversation_id("local-chatgpt%3A712")


def test_tool_at_mention_prefix_still_matches_the_prompt():
    # Shape observed 2026-11-06: the image tool stored as "@<label> " before the text.
    conv = {"current_node": "a", "mapping": {
        "u": {"id": "u", "parent": None, "message": {
            "id": "u", "author": {"role": "user"},
            "content": {"content_type": "text", "parts": [
                "@Crea una imagen Generate an image: a minimalist lighthouse at sunset."]}}},
        "a": {"id": "a", "parent": "u", "message": {
            "id": "a", "author": {"role": "assistant"}, "end_turn": True,
            "content": {"content_type": "text", "parts": ["Aquí está."]}}}}}
    turn = p.turn_after(conv, "Generate an image: a minimalist lighthouse at sunset.", set())
    assert turn.user_id == "u"
    assert p.normalize_prompt("@Create image draw a cat") == "draw a cat"
    assert p.normalize_prompt("@someone else wrote this") == "@someone else wrote this"


class _Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def json(self):
        return self._body


class _Session:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), 0

    async def request(self, method, url, **kw):
        self.calls += 1
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def _done_conv():
    return {"current_node": "a", "mapping": {
        "u": {"id": "u", "parent": None, "message": {
            "id": "u", "author": {"role": "user"},
            "content": {"content_type": "text", "parts": ["hola"]}}},
        "a": {"id": "a", "parent": "u", "message": {
            "id": "a", "author": {"role": "assistant"}, "end_turn": True,
            "status": "finished_successfully",
            "content": {"content_type": "text", "parts": ["respuesta"]}}}}}


async def test_answer_wait_backs_off_on_429_then_succeeds(monkeypatch):
    import ian.providers.chatgpt as cg

    slept = []

    async def fake_sleep(s):
        slept.append(s)
    monkeypatch.setattr(cg.asyncio, "sleep", fake_sleep)
    s = _Session([_Resp(429, headers={"retry-after": "7"}), _Resp(429), _Resp(200, _done_conv())])
    turn = await cg.ChatGPTAdapter()._wait_answer(s, {}, "c1", "hola", set(), timeout=60)
    assert turn.complete and s.calls == 3
    assert slept[:2] == [7.0, 4.0]  # Retry-After honoured, then exponential


async def test_persistent_429_is_a_typed_rate_limit(monkeypatch):
    import ian.providers.chatgpt as cg
    from ian.domain.errors import QuotaExhausted

    clock = iter(range(0, 10_000, 20))
    monkeypatch.setattr(cg.time, "monotonic", lambda: next(clock))

    async def fake_sleep(s):
        return None
    monkeypatch.setattr(cg.asyncio, "sleep", fake_sleep)
    with pytest.raises(QuotaExhausted):
        await cg.ChatGPTAdapter()._wait_answer(_Session([_Resp(429)]), {}, "c1", "hola", set(),
                                               timeout=100)


async def test_rate_limit_gives_up_early_not_after_the_whole_answer_window(monkeypatch):
    import ian.providers.chatgpt as cg
    from ian.domain.errors import QuotaExhausted

    now = [0.0]
    monkeypatch.setattr(cg.time, "monotonic", lambda: now[0])

    async def fake_sleep(s):
        now[0] += s
    monkeypatch.setattr(cg.asyncio, "sleep", fake_sleep)
    with pytest.raises(QuotaExhausted) as err:
        await cg.ChatGPTAdapter()._wait_answer(_Session([_Resp(429)]), {}, "c1", "hola", set(),
                                               timeout=300)
    assert now[0] <= cg.RATE_LIMIT_GIVE_UP_S + cg.MAX_BACKOFF_S  # not ~300 s
    assert "Still rate-limited" in err.value.hint


def test_image_tool_is_not_picked_from_the_menu_on_a_new_chat():
    from ian.providers.chatgpt import ChatGPTAdapter

    new = AskRequest("chatgpt", "draw", tools=("image_generation", "web_search"))
    assert ChatGPTAdapter._menu_tools(new, None) == ["web_search"]
    assert ChatGPTAdapter._menu_tools(new, "c1") == ["image_generation", "web_search"]


async def test_new_request_never_lands_in_an_existing_thread():
    from ian.domain.errors import UpstreamError
    from ian.providers.chatgpt import ChatGPTAdapter

    class _Page:
        def __init__(self, path):
            self.path = path

        async def eval(self, expr):
            return self.path

    await ChatGPTAdapter()._ensure_still_new(_Page("/"), "web_search")  # fine
    with pytest.raises(UpstreamError) as err:
        await ChatGPTAdapter()._ensure_still_new(_Page("/c/6aee3112-79d8"), "image_generation")
    assert "nothing was sent" in err.value.message
