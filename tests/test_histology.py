# -*- coding: utf-8 -*-
import os, asyncio, random
from _bootstrap import tb
from handlers import histology
from html import unescape
from html.parser import HTMLParser
from unittest.mock import patch
from aiogram.types import FSInputFile

ADMIN_ID = next(iter(tb.ADMIN_IDS))

class C(HTMLParser):
    def __init__(self):
        super().__init__(); self.stack=[]; self.problems=[]
    def handle_starttag(self, tag, attrs): self.stack.append(tag)
    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag: self.problems.append(tag)
        else: self.stack.pop()

class FakeUser:
    def __init__(self, uid):
        self.id = uid

class FakeMsg:
    def __init__(self):
        self.edits = []
        self.photos = []
        self.deleted = False
        self.caption_edits = []
    async def edit_text(self, text, **kwargs):
        self.edits.append((text, kwargs.get("reply_markup")))
        return self
    async def edit_caption(self, **kwargs):
        self.caption_edits.append((kwargs.get("caption"), kwargs.get("reply_markup")))
        return self
    async def delete(self):
        self.deleted = True
    async def answer(self, text, **kwargs):
        self.edits.append((text, kwargs.get("reply_markup")))
        return self
    async def answer_photo(self, photo, **kwargs):
        self.photos.append((photo, kwargs.get("caption"), kwargs.get("reply_markup")))
        # Mirrors real aiogram: answer_photo returns a NEW Message object distinct
        # from the message it was called on (the original gets .delete()d elsewhere).
        new_msg = FakeMsg()
        new_msg.photos.append((photo, kwargs.get("caption"), kwargs.get("reply_markup")))
        return new_msg

class FakeCB:
    def __init__(self, data, uid=ADMIN_ID):
        current = tb.HISTOLOGY_GUESS_SESSIONS.get(uid)
        if current and data in {'histology_guess_know', 'histology_guess_dont_know', 'histology_guess_show_answer'}:
            data += f":{current['id']}:{current['index']}"
        self.data = data
        self.from_user = FakeUser(uid)
        self.message = FakeMsg()
        self._answers = []
    async def answer(self, text=None, show_alert=False):
        self._answers.append((text, show_alert))

def kb_texts(markup):
    return [b.text for row in markup.inline_keyboard for b in row]

def check_html(text):
    c = C(); c.feed(text)
    assert not c.stack and not c.problems, (text[:200], c.stack, c.problems)
    assert len(text) <= 4096, len(text)

async def main():
    # 1. Data integrity: every image path exists on disk, every specimen has protocol+images
    total_specimens = 0
    total_images = 0
    for diag_key, diag in tb.HISTOLOGY.items():
        assert diag["specimens"], f"{diag_key} has no specimens"
        for spec in diag["specimens"]:
            total_specimens += 1
            assert spec["protocol"], f"{diag_key}/{spec['id']} missing protocol"
            assert spec["images"], f"{diag_key}/{spec['id']} missing images"
            from services.histology_content import image_caption
            assert len(spec['image_guides']) == len(spec['images']), spec['id']
            for index, guide in enumerate(spec['image_guides']):
                assert guide['kind'] in {'micrograph', 'diagram'}, spec['id']
                assert guide['visible'], spec['id']
                # Telegram photo captions have a 1024-character limit, including header/counter.
                assert len(image_caption(spec, index)) + 40 <= 1024, spec['id']
            assert spec['metadata_note'], spec['id']
            assert spec['sources'] and all(s['url'].startswith('https://') for s in spec['sources'])
            for img in spec["images"]:
                full = os.path.join(tb.HISTOLOGY_IMAGES_DIR, img)
                assert os.path.isfile(full), full
                total_images += 1
            # title/number sanity
            assert spec["title"], spec
            assert spec["number"], spec
    print(f"data integrity OK: {total_specimens} specimens, {total_images} images")

    # 1b. guess_image integrity: every set path exists on disk and is distinct from
    # a "known-bad" set of specimens verified by hand to still contain readable
    # labels/legend text in every available source photo.
    KNOWN_UNRELIABLE = {
        "d3_12", "d3_13", "d3_14", "d3_15", "d3_16", "d3_17", "d3_18", "d3_19",
        "d3_20", "d3_21", "d3_22", "d3_24", "d3_26", "d3_28",
        "d3_29", "d3_30", "d3_31", "d3_32", "d4_46",
    }
    n_guess = 0
    for diag_key, diag in tb.HISTOLOGY.items():
        for spec in diag["specimens"]:
            gi = spec.get("guess_image")
            if gi:
                n_guess += 1
                full = os.path.join(tb.HISTOLOGY_IMAGES_DIR, gi)
                assert os.path.isfile(full), full
                assert spec["id"] not in KNOWN_UNRELIABLE, f"{spec['id']} should not have a guess_image"
            else:
                assert spec["id"] in KNOWN_UNRELIABLE, f"{spec['id']} unexpectedly has no guess_image"
    assert n_guess == 52, n_guess
    print(f"guess_image integrity OK: {n_guess} specimens with a diagnostic source photo")

    # 2. Text rendering HTML-balance + length for every specimen
    for diag_key, diag in tb.HISTOLOGY.items():
        check_html(tb.get_histology_topic_text(diag_key))
        for spec in diag["specimens"]:
            check_html(tb.get_histology_specimen_text(diag_key, spec["id"]))
    print("all specimen/topic texts HTML-balanced and within length limit: OK")

    # 3. The official list and the full diagnostics catalog keep independent navigation.
    assert kb_texts(tb.get_histology_menu_keyboard())[:2] == ["Экзамен", "ДИАГНОСТИКИ"]
    assert kb_texts(histology.get_histology_exam_keyboard())[:4] == [
        "Препараты", "Тесты", "Теоретические вопросы", "УГАДАЙ ПРЕПАРАТ",
    ]
    exam_groups = histology.get_histology_catalog_keyboard(exam=True).inline_keyboard
    diagnostics_groups = histology.get_histology_catalog_keyboard().inline_keyboard
    assert len(diagnostics_groups) == len(tb.HISTOLOGY) + 1
    assert len(exam_groups) == 5
    for key, group in tb.HISTOLOGY.items():
        assert tb.get_histology_topic_keyboard(key).inline_keyboard[0][0].callback_data == (
            f"histology_guess_start:diagnostics:{key}"
        )
        assert {sid for _, sid in histology.get_histology_guess_pool(key, diagnostics=True)} == {
            spec["id"] for spec in group["specimens"]
        }
    assert not histology.get_histology_guess_pool("all", diagnostics=True)
    assert not any(
        button.callback_data.startswith("histology_guess_start:")
        for row in tb.get_histology_topic_keyboard("diagnostika_3", exam=True).inline_keyboard
        for button in row
    )
    assert all(
        exam[0].callback_data == diagnostics[0].callback_data + ":exam"
        for exam, diagnostics in zip(exam_groups[:-1], diagnostics_groups[1:-1])
    )
    exam_topic = FakeCB(exam_groups[0][0].callback_data)
    await tb.cb_histology_topic(exam_topic)
    markup = exam_topic.message.edits[0][1]
    assert markup.inline_keyboard[-1][0].callback_data == "histology_exam_specimens"
    first = next(button for row in markup.inline_keyboard for button in row
                 if button.callback_data.startswith("histology_specimen:"))
    exam_specimen = FakeCB(first.callback_data)
    await tb.cb_histology_specimen(exam_specimen)
    assert "№1. Мазок крови человека" in exam_specimen.message.edits[0][0]
    assert exam_specimen.message.edits[0][1].inline_keyboard[-1][0].callback_data == exam_topic.data
    excluded = FakeCB("histology_specimen:diagnostika_1:d1_01:exam")
    await tb.cb_histology_specimen(excluded)
    assert not excluded.message.edits and excluded._answers[0][1]
    print("histology main menu, official exam list and diagnostics navigation: OK")

    # One shared source, two independent catalogues. Check every real callback and return path.
    missing = {"d1_01", "d1_02", "d1_03", "d1_05", "d1_06", "d1_09", "d1_10", "d3_23", "d3_33"}
    for exam, bank in [(True, histology.histology_content.exam_groups(tb.HISTOLOGY)), (False, tb.HISTOLOGY)]:
        covered = 0
        for group_id, group in bank.items():
            for item in group["specimens"]:
                sid = item["id"]
                keyboard = tb.get_histology_specimen_keyboard(group_id, sid, exam=exam)
                actions = [b.callback_data for row in keyboard.inline_keyboard for b in row
                           if b.callback_data.startswith("histology_protocol:")]
                if not exam and sid in missing:
                    assert not actions, sid
                    continue
                assert len(actions) == 1 and len(actions[0].encode()) <= 64, sid
                opened = FakeCB(actions[0])
                await tb.cb_histology_specimen(opened)
                text, back = opened.message.edits[0]
                check_html(text)
                assert "Протокол описания" in text and "Практикум" in text
                assert len(text.encode("utf-16-le")) <= 8192
                assert back.inline_keyboard[-1][0].callback_data == actions[0].replace("histology_protocol:", "histology_specimen:")
                covered += 1
        assert covered == (50 if exam else 62)
    for data in ("histology_protocol:diagnostika_3:d3_23", "histology_protocol:diagnostika_2:d2_01:exam"):
        unavailable = FakeCB(data)
        await tb.cb_histology_specimen(unavailable)
        assert not unavailable.message.edits and unavailable._answers[0][1]
    print("histology practical protocols, markup and navigation: OK")

    questions = histology.histology_exam.theory_questions()
    assert list(questions) == list(range(1, 98))
    pictures = set()
    sources = set()
    for section in histology.histology_exam.theory_catalog():
        for row in section["questions"]:
            n = row["number"]
            question = questions[n]
            assert question["paragraphs"]
            rendered = []
            for page in range(len(histology._theory_pages(question))):
                cb = FakeCB(f"histology_theory_q:{n}:{section['id']}:{page}")
                await histology.cb_histology_theory_answer(cb)
                body, keyboard = cb.message.edits[0]
                check_html(body)
                rendered.append(unescape(body))
                buttons = [b.callback_data for line in keyboard.inline_keyboard for b in line]
                assert buttons[-1] == f"histology_theory:{section['id']}"
                assert [b for b in buttons if b.startswith("histology_theory_source:")] == [
                    f"histology_theory_source:{n}:{p}" for p in question["source_pages"]
                ]
                for data in buttons:
                    assert len(data.encode()) <= 64
                    if data.startswith("histology_theory_source:"):
                        source = FakeCB(data)
                        await histology.cb_histology_theory_source(source)
                        file, caption, _ = source.message.photos[0]
                        page_number = int(data.split(":")[-1])
                        assert file.path.name == f"{page_number:02}.jpg" and file.path.is_file()
                        assert f"№{n} · стр. {page_number} " in caption
                        sources.add(page_number)
                    if data.startswith("histology_theory_pic:"):
                        picture = FakeCB(data)
                        await histology.cb_histology_theory_image(picture)
                        file, caption, _ = picture.message.photos[0]
                        assert os.path.isfile(file.path) and len(caption) < 1024
                        pictures.add(file.path)
            for paragraph in question["paragraphs"]:
                assert any(paragraph["text"] in body for body in rendered)
    assert len(pictures) == 44
    assert sources == set(range(1, 83))
    assert questions[8]["source_pages"] == questions[9]["source_pages"] == [5, 6]
    assert questions[92]["source_pages"] == [73, 74, 75]
    assert histology.histology_exam.theory_source_page(1, 82) is None
    assert histology.histology_exam.theory_source_page(98, 1) is None
    assert questions[92]["paragraphs"][0]["label"] == "Оплодотворение"
    assert sum("image" in p for p in questions[82]["paragraphs"]) == 2
    with patch.object(histology, "can_visit", return_value=False):
        locked = FakeCB("histology_theory_pic:92:3")
        await histology.cb_histology_theory_image(locked)
        assert not locked.message.photos and locked.message.edits
        locked = FakeCB("histology_theory_source:92:74")
        await histology.cb_histology_theory_source(locked)
        assert not locked.message.photos and locked.message.edits
    print("97 histology answers, 82 source pages and 44 illustrations: OK")

    # An existing button should still open the same topic after renumbering.
    theory = FakeCB("histology_theory_q:100:98")
    await histology.cb_histology_theory_answer(theory)
    assert "Роль кафедры" in theory.message.edits[0][0]
    check_html(theory.message.edits[0][0])
    review = FakeCB("histology_test_review:455")
    await histology.cb_histology_test_review(review)
    assert "Спорное задание" in review.message.edits[0][0]
    start = FakeCB("histology_test_start")
    await histology.cb_histology_tests(start)
    session = histology._TEST_SESSIONS[ADMIN_ID]
    assert len(session["questions"]) == 30
    for index, item in enumerate(session["questions"]):
        choice = FakeCB(f"histology_test_pick:{session['id']}:{index}:{item['correct_option']}")
        await histology.cb_histology_test_session(choice)
        assert "Верно." in choice.message.edits[0][0]
        await histology.cb_histology_test_session(choice)  # retry must not count twice
        advance = FakeCB(f"histology_test_next:{session['id']}:{index}")
        await histology.cb_histology_test_session(advance)
    assert "30 из 30" in advance.message.edits[0][0]
    assert ADMIN_ID not in histology._TEST_SESSIONS
    assert "№455." not in review.message.edits[0][0]

    topic = FakeCB("histology_test_topic:reproduction")
    await histology.cb_histology_test_topic(topic)
    assert kb_texts(topic.message.edits[0][1])[0] == "Начать тест · вопросов: 77"
    topic_start = FakeCB("histology_test_start:reproduction")
    await histology.cb_histology_tests(topic_start)
    assert "Вопрос 1 из 77" in topic_start.message.edits[0][0]
    session = histology._TEST_SESSIONS[ADMIN_ID]
    key = session["id"]
    for index, item in enumerate(session["questions"]):
        assert item["module_id"] == "reproduction"
        option = item["correct_option"] or 1
        pick = FakeCB(f"histology_test_pick:{key}:{index}:{option}")
        await histology.cb_histology_test_session(pick)
        assert f"№{item['number']}." not in pick.message.edits[0][0]
        if index == 1:
            previous = FakeCB(f"histology_test_prev:{key}:1")
            await histology.cb_histology_test_session(previous)
            assert "Вопрос 1 из 77" in previous.message.edits[0][0]
            assert "Твой ответ" in previous.message.edits[0][0]
            await histology.cb_histology_test_session(FakeCB(f"histology_test_next:{key}:0"))
        advance = FakeCB(f"histology_test_next:{key}:{index}")
        await histology.cb_histology_test_session(advance)
    result = advance.message.edits[0][0]
    disputed = sum(q["correct_option"] is None for q in session["questions"])
    assert f"{77 - disputed} из {77 - disputed}" in result
    assert f"Спорных заданий без балла: {disputed}" in result
    assert "Оценка" not in result
    assert ADMIN_ID not in histology._TEST_SESSIONS
    print("theory, random exam and complete topic run with back navigation: OK")

    # 4. Opening the subject and taking a sample never starts the timer.
    assert tb.HISTOLOGY_PUBLIC is False
    non_admin = random.randint(10_000_000, 99_999_999)
    assert not tb.histology_access_ok(non_admin)
    assert str(non_admin) not in tb.stats["exam_trial_access"]
    cb = FakeCB("histology_menu", uid=non_admin)
    await tb.cb_histology_menu(cb)
    assert cb.message.edits
    first_text, first_kb = cb.message.edits[0]
    assert "Гистология" in first_text and "Угадай препарат · пример" in kb_texts(first_kb)
    sample = FakeCB("study_sample:histology:0", uid=non_admin)
    await tb.cb_study_sample(sample)
    hist_reply = FakeCB("study_answer:histology:0:0", uid=non_admin)
    await tb.cb_study_sample(hist_reply)
    anatomy_sample = FakeCB("study_answer:anatomy_tests:0:0", uid=non_admin)
    await tb.cb_study_sample(anatomy_sample)
    assert "Верно" in anatomy_sample.message.edits[0][0]
    assert "Следующий вопрос" in kb_texts(anatomy_sample.message.edits[0][1])
    assert str(non_admin) not in tb.stats["exam_trial_access"]
    activation = FakeCB("study_trial:histology", uid=non_admin)
    await tb.cb_study_trial(activation)
    active_text, active_kb = activation.message.edits[0]
    assert "Экзамен" in kb_texts(active_kb)
    assert "Пробный доступ до" in active_text and tb.has_histology_temp_access(non_admin)
    assert tb.anatomy_access_ok(non_admin)
    expiry = tb.get_histology_temp_expiry(non_admin)
    hours_left = (expiry - tb.time.time()) / 3600
    assert 11.9 < hours_left <= 12.0, hours_left
    print("explicit activation unlocks the shared 12-hour trial: OK")

    # 4b. Returning keeps the deadline and shows the same content without a separate warning.
    cb2 = FakeCB("histology_menu", uid=non_admin)
    await tb.cb_histology_menu(cb2)
    assert len(cb2.message.edits) == 1
    assert "Экзамен" in kb_texts(cb2.message.edits[0][1])
    assert tb.get_histology_temp_expiry(non_admin) == expiry
    assert str(non_admin) not in tb.stats["histology_warnings"]
    print("repeat visit keeps the same trial deadline: OK")

    # 4c. Trial expires and shows both ways to restore access.
    tb.stats["exam_trial_access"][str(non_admin)] = tb.time.time() - 1
    assert not tb.histology_access_ok(non_admin)
    cb3 = FakeCB("histology_menu", uid=non_admin)
    await tb.cb_histology_menu(cb3)
    assert cb3.message.edits, "locked screen should render"
    locked_text, locked_kb = cb3.message.edits[0]
    check_html(locked_text)
    assert "Пробный доступ закончился" in locked_text
    assert any("449 ⭐" in t for t in kb_texts(locked_kb))
    assert any("Пригласить однокурсников" in t for t in kb_texts(locked_kb))
    print("exhausted trial + no referrals/subscription -> locked screen: OK")
    tb.stats["exam_trial_access"].pop(str(non_admin), None)

    # 4d. Referral threshold alone (no subscription, no trial) unlocks Histology for the current
    # month, bypassing the trial/warning system entirely (see get_referral_count_this_month —
    # referral-based access is now a monthly-recurring requirement, not a one-time-forever unlock)
    referral_uid = random.randint(10_000_000, 99_999_999)
    assert not tb.histology_access_ok(referral_uid)
    tb.stats["referrals"][str(referral_uid)] = [str(i) for i in range(tb.REFERRAL_FULL_ACCESS_THRESHOLD)]
    tb.stats["referral_monthly"][str(referral_uid)] = {
        "month": tb._current_referral_month_key(), "count": tb.REFERRAL_FULL_ACCESS_THRESHOLD,
    }
    assert tb.histology_access_ok(referral_uid)
    cb_ref = FakeCB("histology_menu", uid=referral_uid)
    await tb.cb_histology_menu(cb_ref)
    assert "Экзамен" in kb_texts(cb_ref.message.edits[0][1])
    assert str(referral_uid) not in tb.stats["exam_trial_access"], "referral access shouldn't touch the trial"
    tb.stats["referrals"].pop(str(referral_uid), None)
    tb.stats["referral_monthly"].pop(str(referral_uid), None)
    print("referral threshold alone unlocks Histology this month, bypassing the trial: OK")

    # 4e. Section promo: makes Histology free for everyone until it expires
    promo_uid = random.randint(10_000_000, 99_999_999)
    assert not tb.histology_access_ok(promo_uid)
    assert not tb.is_section_promo_active("histology")
    until = tb.start_section_promo("histology", 3600)
    assert until > tb.time.time()
    assert tb.is_section_promo_active("histology")
    assert tb.histology_access_ok(promo_uid)
    cb_promo = FakeCB("histology_menu", uid=promo_uid)
    await tb.cb_histology_menu(cb_promo)
    promo_text, promo_kb = cb_promo.message.edits[0]
    assert "Гистология" in promo_text
    # expire it (simulate time passing) -> access reverts to referral/subscription rule
    tb.stats["section_promos"]["histology"] = tb.time.time() - 1
    assert not tb.is_section_promo_active("histology")
    assert not tb.histology_access_ok(promo_uid)
    tb.stats["section_promos"].pop("histology", None)
    print("section promo grants temporary access to everyone, then expires: OK")

    # 5. Admin flow: menu -> topic -> specimen -> image carousel (diagnostika_1, spec d1_01)
    cb1 = FakeCB("histology_menu")
    await tb.cb_histology_menu(cb1)
    assert cb1.message.edits, "expected menu render"
    print("admin sees histology menu: OK")

    cb2 = FakeCB("histology_topic:diagnostika_1")
    await tb.cb_histology_topic(cb2)
    assert cb2.message.edits
    topic_text, topic_kb = cb2.message.edits[0]
    assert "Диагностика №1" in topic_text
    assert any("№1." in t for t in kb_texts(topic_kb))
    print("topic view diagnostika_1: OK")

    cb3 = FakeCB("histology_specimen:diagnostika_1:d1_01")
    await tb.cb_histology_specimen(cb3)
    assert cb3.message.edits
    spec_text, spec_kb = cb3.message.edits[0]
    assert "Жировые включения" in spec_text
    assert "Осмиевая" in spec_text
    assert any("Изображения" in t for t in kb_texts(spec_kb))
    print("specimen view d1_01: OK")

    cb4 = FakeCB("histology_img:diagnostika_1:d1_01:0")
    await tb.cb_histology_img(cb4)
    assert cb4.message.deleted
    assert cb4.message.photos, "expected a photo to be sent"
    photo, caption, img_kb = cb4.message.photos[0]
    assert isinstance(photo, FSInputFile)
    assert "1/1" in caption
    print("image carousel single-photo d1_01: OK")

    # 6. Multi-image carousel navigation, including a teaching diagram.
    spec = tb.get_histology_specimen("diagnostika_2", "d2_02")
    image_count = len(spec["images"])
    assert image_count > 1
    cb5 = FakeCB("histology_img:diagnostika_2:d2_02:0")
    await tb.cb_histology_img(cb5)
    _, cap5, kb5 = cb5.message.photos[0]
    assert f"1/{image_count}" in cap5
    assert "Ориентиры:" in cap5
    assert not any(b.text == "⬅️" for row in kb5.inline_keyboard for b in row)
    assert any(b.text == "➡️" for row in kb5.inline_keyboard for b in row)

    cb6 = FakeCB(f"histology_img:diagnostika_2:d2_02:{image_count - 1}")
    await tb.cb_histology_img(cb6)
    _, cap6, kb6 = cb6.message.photos[0]
    assert f"{image_count}/{image_count}" in cap6
    assert "Учебная схема, не микрофотография" in cap6
    assert any(b.text == "⬅️" for row in kb6.inline_keyboard for b in row)
    assert not any(b.text == "➡️" for row in kb6.inline_keyboard for b in row)
    print("multi-photo carousel nav d2_02: OK")

    # 7. Out-of-range image index rejected
    cb7 = FakeCB("histology_img:diagnostika_1:d1_01:5")
    await tb.cb_histology_img(cb7)
    assert cb7._answers and cb7._answers[0][1] is True and not cb7.message.photos
    print("out-of-range image index blocked: OK")

    # 8. Unknown topic/specimen rejected gracefully
    cb8 = FakeCB("histology_topic:diagnostika_99")
    await tb.cb_histology_topic(cb8)
    assert cb8._answers and cb8._answers[0][1] is True and not cb8.message.edits
    cb9 = FakeCB("histology_specimen:diagnostika_1:nope")
    await tb.cb_histology_specimen(cb9)
    assert cb9._answers and cb9._answers[0][1] is True and not cb9.message.edits
    print("unknown topic/specimen handled: OK")

    # 9. Diagnostika_3 complete (23/23) — no partial-progress note
    d3_text = tb.get_histology_topic_text("diagnostika_3")
    assert "<b>23</b>" in d3_text
    assert "добавим по мере поступления" not in d3_text
    print("diagnostika_3 complete, no partial-progress note: OK")

    # 9b. Diagnostika_4 complete at its achievable max (20/20, items 36/38 permanently
    # have no slide in the source presentation, so they're excluded from total_official)
    d4_text = tb.get_histology_topic_text("diagnostika_4")
    assert "<b>20</b>" in d4_text
    assert "добавим по мере поступления" not in d4_text
    specs4 = {s["number"] for s in tb.HISTOLOGY["diagnostika_4"]["specimens"]}
    assert 36 not in specs4 and 38 not in specs4
    assert specs4 == set(range(34, 56)) - {36, 38}
    print("diagnostika_4 complete (20 specimens, 36/38 permanently skipped): OK")

    # 9c. Diagnostika_5 complete (8/8), new topic
    d5_text = tb.get_histology_topic_text("diagnostika_5")
    assert "<b>8</b>" in d5_text
    assert "добавим по мере поступления" not in d5_text
    specs5 = {s["number"] for s in tb.HISTOLOGY["diagnostika_5"]["specimens"]}
    assert specs5 == set(range(56, 64))
    print("diagnostika_5 complete (8 specimens): OK")

    # 9d. Full perechen coverage: 61 of 63 official items achievable, all present
    all_numbers = set()
    for diag_key in ["diagnostika_2", "diagnostika_3", "diagnostika_4", "diagnostika_5"]:
        all_numbers |= {s["number"] for s in tb.HISTOLOGY[diag_key]["specimens"]}
    assert all_numbers == set(range(1, 64)) - {36, 38}
    print("full official perechen (items 1-63, minus no-slide 36/38) fully covered: OK")

    # 10. Course-menu button (Histology appears in both 1st and 2nd course submenus): always
    # visible, labeled per access level while HISTOLOGY_PUBLIC=False
    assert tb._histology_menu_label(ADMIN_ID) == "🔬 Гистология (админ)"
    assert tb._histology_menu_label(non_admin) == "🔬 Гистология · можно попробовать"
    admin_course1 = tb.get_course_menu_keyboard(1, user_id=ADMIN_ID)
    assert "🔬 Гистология (админ)" in kb_texts(admin_course1)
    non_admin_course2 = tb.get_course_menu_keyboard(2, user_id=non_admin)
    assert "🔬 Гистология · можно попробовать" in kb_texts(non_admin_course2)
    print("course menu gating: OK")

    # 11. is_gated_callback exempts histology (should behave like anatomy: never gated)
    assert not tb.is_gated_callback("histology_menu")
    assert not tb.is_gated_callback("histology_topic:diagnostika_1")
    assert not tb.is_gated_callback("histology_img:diagnostika_1:d1_01:0")
    assert not tb.is_gated_callback("histology_guess_start:all")
    print("histology callbacks exempt from referral gate: OK")

    # 12. Guess-the-specimen mode: exhausted-trial non-admin blocked (same gate as histology_menu)
    tb.stats["histology_temp_access"][str(non_admin)] = tb.time.time() - 1
    tb.stats["histology_warnings"][str(non_admin)] = {"count": tb.REFERRAL_WARNING_THRESHOLD, "last_warn_at": 0}
    cb_g0 = FakeCB("histology_guess_start:all", uid=non_admin)
    await tb.cb_histology_guess_start(cb_g0)
    assert cb_g0._answers and cb_g0._answers[0][1] is True
    assert not cb_g0.message.deleted and not cb_g0.message.photos
    for callback, data in (
        (tb.cb_histology_guess_show_answer, "histology_guess_show_answer:old:0"),
        (tb.cb_histology_guess_answer, "histology_guess_know:old:0"),
    ):
        expired = FakeCB(data, uid=non_admin)
        await callback(expired)
        assert expired._answers[0][1] and "Пробный доступ закончился" in expired.message.edits[0][0]
    tb.stats["histology_temp_access"].pop(str(non_admin), None)
    tb.stats["histology_warnings"].pop(str(non_admin), None)
    print("guess mode blocked once trial exhausted: OK")

    # 13. Guess mode: a diagnostic group with 21 exam specimens supplies a session of 10.
    assert ADMIN_ID not in tb.HISTOLOGY_GUESS_SESSIONS
    cb_g1 = FakeCB("histology_guess_start:diagnostika_3")
    await tb.cb_histology_guess_start(cb_g1)
    assert cb_g1.message.deleted
    assert cb_g1.message.photos, "expected a question photo to be sent"
    session = tb.HISTOLOGY_GUESS_SESSIONS[ADMIN_ID]
    assert session["scope"] == "diagnostika_3"
    assert len(session["items"]) == 10
    assert all(diag_key == "diagnostika_3" for diag_key, _ in session["items"])
    q_photo, q_caption, q_kb = cb_g1.message.photos[0]
    assert isinstance(q_photo, FSInputFile)
    assert "1/10" in q_caption
    assert "Практический зачёт" in q_caption
    # question caption must not leak the answer (title)
    diag_key0, spec_id0 = session["items"][0]
    spec0 = tb.get_histology_specimen(diag_key0, spec_id0, exam=True)
    assert spec0["title"] not in q_caption
    assert any("Показать ответ" in t for t in kb_texts(q_kb))
    print("guess mode session start (scoped): OK")

    # 14. Show answer edits the CAPTION of the sent photo message (not the deleted original)
    photo_msg = session["msg"]
    cb_g2 = FakeCB("histology_guess_show_answer")
    await tb.cb_histology_guess_show_answer(cb_g2)
    assert photo_msg.caption_edits, "expected caption edit on the photo message"
    ans_caption, ans_kb = photo_msg.caption_edits[0]
    assert spec0["title"] in ans_caption
    assert any("Угадал" in t for t in kb_texts(ans_kb))
    assert any("Не угадал" in t for t in kb_texts(ans_kb))
    print("guess mode show answer edits correct message: OK")

    # 15. Answering advances to next question (new photo message, index 2/10)
    cb_g3 = FakeCB("histology_guess_know")
    await tb.cb_histology_guess_answer(cb_g3)
    assert tb.HISTOLOGY_GUESS_SESSIONS[ADMIN_ID]["know"] == 1
    assert tb.HISTOLOGY_GUESS_SESSIONS[ADMIN_ID]["index"] == 1
    _, cap2, _ = cb_g3.message.photos[0]
    assert "2/10" in cap2
    print("guess mode advances after answering: OK")

    # 16. Stop mid-session records summary and clears session
    cb_g4 = FakeCB("histology_guess_stop")
    await tb.cb_histology_guess_stop(cb_g4)
    assert ADMIN_ID not in tb.HISTOLOGY_GUESS_SESSIONS
    print("guess mode stop clears session: OK")

    # 17. Empty pool (unknown scope) handled gracefully
    cb_g5 = FakeCB("histology_guess_start:nope")
    await tb.cb_histology_guess_start(cb_g5)
    assert cb_g5._answers and cb_g5._answers[0][1] is True
    assert ADMIN_ID not in tb.HISTOLOGY_GUESS_SESSIONS
    print("guess mode unknown scope handled: OK")

    # 17b. The practical pool and bot catalog share the 2026–2027 exam list.
    from services.histology_content import exam_specimens
    assert {sid for _, sid in tb.get_histology_guess_pool("all")} == set(exam_specimens())
    assert len(exam_specimens()) == 50
    assert tb.get_histology_guess_pool("diagnostika_1") == []
    pool3 = tb.get_histology_guess_pool("diagnostika_3")
    assert len(pool3) == 21
    assert "exam-duodenum" in {sid for _, sid in pool3}
    cb_g3s = FakeCB("histology_guess_start:diagnostika_3")
    await tb.cb_histology_guess_start(cb_g3s)
    assert len(tb.HISTOLOGY_GUESS_SESSIONS[ADMIN_ID]["items"]) == tb.HISTOLOGY_GUESS_SESSION_SIZE
    await tb.cb_histology_guess_stop(FakeCB("histology_guess_stop"))
    practice = FakeCB("histology_guess_start:diagnostics:diagnostika_3")
    await tb.cb_histology_guess_start(practice)
    session = tb.HISTOLOGY_GUESS_SESSIONS[ADMIN_ID]
    assert session["diagnostics"]
    expected = {s["id"] for s in tb.HISTOLOGY["diagnostika_3"]["specimens"]}
    assert len(session["items"]) == len(expected) == 23
    assert {sid for _, sid in session["items"]} == expected
    assert "Диагностика №3" in practice.message.photos[0][1]
    _, first_id = session["items"][0]
    await tb.cb_histology_guess_show_answer(FakeCB("histology_guess_show_answer"))
    assert tb.get_histology_specimen("diagnostika_3", first_id)["title"] in session["msg"].caption_edits[-1][0]
    with patch.object(histology, "record_histology_result") as save_exam:
        await tb.cb_histology_guess_answer(FakeCB("histology_guess_know"))
        save_exam.assert_not_called()
    assert session["know"] == 1 and session["index"] == 1
    await tb.cb_histology_guess_stop(FakeCB("histology_guess_stop"))
    summary_buttons = session["msg"].caption_edits[-1][1].inline_keyboard
    assert [row[0].callback_data for row in summary_buttons] == [
        "histology_guess_start:diagnostics:diagnostika_3",
        "histology_topic:diagnostika_3",
    ]
    print("guess mode pool matches the official exam list: OK")

    # A reviewed photo opens in its exam card and keeps its own caption after reveal.
    photo_file = "_exam_2026/d3_12.jpg"
    caption = "Ориентир на фото < 100×.\nСледующая строка."
    group, specimen_id = "diagnostika_3", "d3_11"
    photo_catalog = {specimen_id: [{"file": photo_file, "caption": caption, "quiz_file": photo_file}]}
    with patch.object(histology.histology_content, "exam_photo_catalog", return_value=photo_catalog):
        keyboard = tb.get_histology_specimen_keyboard(group, specimen_id, exam=True)
        photo_button = keyboard.inline_keyboard[0][0]
        assert "Экзаменационные фото" in photo_button.text
        gallery = FakeCB(photo_button.callback_data)
        await histology.cb_histology_img(gallery)
        assert caption in gallery.message.photos[0][1]

        with (
            patch.object(histology, "get_histology_guess_pool", return_value=[(group, specimen_id)]),
            patch.object(histology.random, "choice", side_effect=lambda variants: variants[-1]),
        ):
            prompt = FakeCB("histology_guess_start:all")
            await tb.cb_histology_guess_start(prompt)
        sent_photo, prompt_caption, _ = prompt.message.photos[0]
        assert sent_photo.path == os.path.join(tb.HISTOLOGY_IMAGES_DIR, photo_file)
        assert caption not in prompt_caption
        await tb.cb_histology_guess_show_answer(FakeCB("histology_guess_show_answer"))
        revealed = tb.HISTOLOGY_GUESS_SESSIONS[ADMIN_ID]["msg"]
        assert caption in revealed.caption_edits[0][0]
        await tb.cb_histology_guess_stop(FakeCB("histology_guess_stop"))

    long_note = (caption + " 🔬\n") * 120
    short_caption, separate_note = histology._photo_caption("Препарат", long_note, "1/1")
    assert len(short_caption.encode("utf-16-le")) <= 2048
    note_message = FakeMsg()
    await histology._send_photo_note(note_message, separate_note)
    assert len(note_message.edits) > 1
    assert unescape("".join(page for page, _ in note_message.edits)) == long_note

    # 18. Full run-through to completion (scope=all) tallies know/dont_know and ends with summary
    cb_start = FakeCB("histology_guess_start:all")
    await tb.cb_histology_guess_start(cb_start)
    total = len(tb.HISTOLOGY_GUESS_SESSIONS[ADMIN_ID]["items"])
    assert total == tb.HISTOLOGY_GUESS_SESSION_SIZE
    last_msg = None
    for i in range(total):
        last_msg = tb.HISTOLOGY_GUESS_SESSIONS[ADMIN_ID]["msg"]
        cb_show = FakeCB("histology_guess_show_answer")
        await tb.cb_histology_guess_show_answer(cb_show)
        data = "histology_guess_know" if i % 2 == 0 else "histology_guess_dont_know"
        cb_ans = FakeCB(data)
        await tb.cb_histology_guess_answer(cb_ans)
    assert ADMIN_ID not in tb.HISTOLOGY_GUESS_SESSIONS, "session should be cleared after last question"
    assert last_msg.caption_edits, "expected summary written via caption edit"
    summary_caption, summary_kb = last_msg.caption_edits[-1]
    assert "Препараты закончились" in summary_caption
    assert "Отвечено: 10" in summary_caption
    assert any("Пройти ещё раз" in t for t in kb_texts(summary_kb))
    print("guess mode full run-through -> summary: OK")

    # 13. Admin promo trigger: non-admin blocked, confirm previews, go starts a 24h promo + broadcasts
    orig_broadcast = tb._broadcast
    broadcast_calls = []
    async def fake_broadcast(text, keyboard=None):
        broadcast_calls.append((text, keyboard))
    tb._broadcast = fake_broadcast

    tb.stats["section_promos"].pop("histology", None)
    non_admin2 = random.randint(10_000_000, 99_999_999)
    cb_nb = FakeCB("admin_histology_promo_confirm", uid=non_admin2)
    await tb.cb_admin_histology_promo_confirm(cb_nb)
    assert not cb_nb.message.edits
    print("promo trigger non-admin blocked: OK")

    cb_confirm = FakeCB("admin_histology_promo_confirm")
    await tb.cb_admin_histology_promo_confirm(cb_confirm)
    assert cb_confirm.message.edits
    confirm_text, confirm_kb = cb_confirm.message.edits[0]
    check_html(confirm_text)
    assert "24 часа" in confirm_text
    assert any("Да, открыть на 24ч" in t for t in kb_texts(confirm_kb))
    print("promo trigger preview renders: OK")

    cb_go = FakeCB("admin_histology_promo_go")
    await tb.cb_admin_histology_promo_go(cb_go)
    await asyncio.sleep(0)  # let the asyncio.create_task(announce_histology_promo_start()) run
    assert tb.is_section_promo_active("histology")
    assert broadcast_calls, "expected a broadcast announcing the promo"
    check_html(broadcast_calls[0][0])
    assert "Гистология" in broadcast_calls[0][0]
    print("promo go activates promo + broadcasts: OK")

    cb_go_twice = FakeCB("admin_histology_promo_go")
    await tb.cb_admin_histology_promo_go(cb_go_twice)
    assert cb_go_twice._answers and cb_go_twice._answers[0][1] is True
    assert len(broadcast_calls) == 1, "second start attempt must not broadcast again"
    print("promo go blocks double-start while active: OK")

    tb.stats["section_promos"].pop("histology", None)
    tb._broadcast = orig_broadcast

    print("ALL HISTOLOGY TESTS PASSED")

asyncio.run(main())
