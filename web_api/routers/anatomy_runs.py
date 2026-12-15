import asyncio
import random

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import learning
from ..deps import get_current_user_id, get_fresh_bot_module, require_anatomy_test_access
from .subjects import _anatomy_exam_question_by_num, _anatomy_exam_public_question, ANATOMY_EXAM_OPTION_LETTERS
from services.anatomy_feedback import get_anatomy_answer_feedback

router = APIRouter(prefix='/api/v1/anatomy/exam', tags=['anatomy'], dependencies=[Depends(require_anatomy_test_access)])


class Start(BaseModel):
    kind: str = 'part'
    part_id: int | None = None
    rating: bool = False
    from_run_id: str | None = None


class Answer(BaseModel):
    position: int = Field(ge=0)
    selected_index: int = Field(ge=0, le=4)


class Preferences(BaseModel):
    rating: bool


@router.get('/preferences')
def preferences(user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    return {'rating': tb.get_anatomy_exam_test_mode(user_id) == 'rating'}


@router.post('/preferences')
async def set_preferences(body: Preferences, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    tb.set_anatomy_exam_test_mode(user_id, 'rating' if body.rating else 'normal')
    return {'rating': body.rating}


def _public(tb, run):
    if not run:
        return None
    if run.get('bank_version', 'legacy_1040') != tb.ANATOMY_EXAM_BANK_VERSION:
        raise HTTPException(
            status_code=409,
            detail='Эта незавершённая попытка относится к предыдущей версии банка. Начни новую попытку.',
        )
    questions = {
        number: _anatomy_exam_question_by_num(tb, number)
        for number in run['queue']
    }
    public_answers = []
    for saved in run['answers']:
        question = questions[saved['question_num']]
        letters = [letter for letter in ANATOMY_EXAM_OPTION_LETTERS if letter in question['options']]
        chosen = saved['chosen']
        feedback = get_anatomy_answer_feedback(
            question,
            chosen,
            feedback_items=tb.ANATOMY_EXAM_TEST_FEEDBACK_ITEMS,
            feedback_by_signature=tb.ANATOMY_EXAM_TEST_FEEDBACK_BY_SIGNATURE,
            legacy_explanations=tb.ANATOMY_EXAM_TEST_EXPLANATIONS,
            legacy_explanations_by_signature=tb.ANATOMY_EXAM_LEGACY_EXPLANATIONS_BY_SIGNATURE,
        )
        public_answers.append({
            **saved,
            'correct': bool(saved['correct']),
            'selected_index': letters.index(chosen),
            'correct_index': letters.index(question['correct']),
            'correct_letter': question['correct'],
            'correct_text': question['options'][question['correct']],
            'explanation': feedback['correct_explanation'],
            'wrong_explanation': feedback['wrong_explanation'],
            'correct_explanation': feedback['correct_explanation'],
            'source_warning': feedback['source_warning'],
        })
    return {
        **run,
        'questions': [_anatomy_exam_public_question(questions[n]) for n in run['queue']],
        # Only already submitted positions are enriched with their key and feedback.  The
        # unanswered tail still contains public question data only, so navigation cannot
        # reveal future answers.
        'answers': public_answers,
    }


@router.post('/runs')
async def start(body: Start, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    if body.kind == 'part':
        part = next((p for p in tb.ANATOMY_EXAM_TEST_PARTS if p['id'] == body.part_id), None)
        if part is None:
            raise HTTPException(status_code=404, detail='Часть не найдена')
        nums = [q['num'] for q in part['questions']]
    elif body.kind == 'flash':
        pool = [q['num'] for p in tb.ANATOMY_EXAM_TEST_PARTS for q in p['questions']]
        nums = random.sample(pool, min(50, len(pool)))
    elif body.kind == 'exam':
        pool = {q['num'] for p in tb.ANATOMY_EXAM_TEST_PARTS for q in p['questions']}
        if len(pool) < 100:
            raise HTTPException(status_code=503, detail='Недостаточно вопросов для экзамена')
        nums = random.sample(sorted(pool), 100)
    elif body.kind == 'mistakes':
        if body.from_run_id:
            previous = await asyncio.to_thread(learning.get_anatomy_run, user_id, body.from_run_id)
            if previous.get('bank_version') != tb.ANATOMY_EXAM_BANK_VERSION or not previous['finished_at']:
                raise HTTPException(status_code=409, detail='Сначала заверши текущую попытку')
            nums = [saved['question_num'] for saved in previous['answers'] if not saved['correct']]
        else:
            nums = await asyncio.to_thread(
                learning.get_anatomy_mistakes, user_id, tb.ANATOMY_EXAM_BANK_VERSION
            )
        if not nums:
            raise HTTPException(status_code=409, detail='Ошибок для повторения нет')
    else:
        raise HTTPException(status_code=422, detail='Неизвестный режим')
    run = await asyncio.to_thread(
        learning.create_anatomy_run,
        user_id,
        'miniapp',
        body.kind,
        body.rating and body.kind == 'part',
        nums,
        None,
        tb.ANATOMY_EXAM_BANK_VERSION,
    )
    return _public(tb, run)


@router.post('/runs/{run_id}/finish')
async def finish(run_id: str, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    run = await asyncio.to_thread(learning.get_anatomy_run, user_id, run_id)
    if run.get('bank_version') != tb.ANATOMY_EXAM_BANK_VERSION:
        raise HTTPException(status_code=409, detail='Версия банка изменилась. Начни новую попытку.')
    return _public(tb, await asyncio.to_thread(learning.finish_anatomy_run, user_id, run_id))


@router.get('/runs/active')
async def active(user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    return _public(
        tb,
        await asyncio.to_thread(
            learning.active_anatomy_run, user_id, 'miniapp', tb.ANATOMY_EXAM_BANK_VERSION
        ),
    )


@router.get('/runs/unfinished')
async def unfinished(user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    runs = await asyncio.to_thread(
        learning.unfinished_anatomy_runs, user_id, 'miniapp', tb.ANATOMY_EXAM_BANK_VERSION
    )
    part_by_question = {
        question['num']: part for part in tb.ANATOMY_EXAM_TEST_PARTS
        for question in part['questions']
    }
    for run in runs:
        if run['kind'] == 'part':
            part = part_by_question.get(run['first_question_num'])
            run['title'] = part['title'] if part else 'Тематическая часть'
        elif run['kind'] == 'flash':
            run['title'] = 'Тренировка · флеш-тест'
        elif run['kind'] == 'exam':
            run['title'] = 'Экзамен'
        else:
            run['title'] = 'Работа над ошибками'
    return runs


@router.get('/runs/{run_id}')
async def get(run_id: str, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    return _public(tb, await asyncio.to_thread(learning.get_anatomy_run, user_id, run_id))


@router.post('/runs/{run_id}/answer')
async def answer(run_id: str, body: Answer, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    run = await asyncio.to_thread(learning.get_anatomy_run, user_id, run_id)
    if run.get('bank_version', 'legacy_1040') != tb.ANATOMY_EXAM_BANK_VERSION:
        raise HTTPException(status_code=409, detail='Версия банка изменилась. Начни новую попытку.')
    if body.position >= len(run['queue']):
        raise HTTPException(status_code=409, detail='Вопрос устарел')
    question = _anatomy_exam_question_by_num(tb, run['queue'][body.position])
    letters = [letter for letter in ANATOMY_EXAM_OPTION_LETTERS if letter in question['options']]
    if body.selected_index >= len(letters):
        raise HTTPException(status_code=422, detail='Некорректный вариант')
    correct_index = letters.index(question['correct'])
    chosen = letters[body.selected_index]
    await asyncio.to_thread(learning.answer_anatomy_run, user_id, run_id, body.position, question['num'], chosen, body.selected_index == correct_index)
    feedback = get_anatomy_answer_feedback(
        question,
        chosen,
        feedback_items=tb.ANATOMY_EXAM_TEST_FEEDBACK_ITEMS,
        feedback_by_signature=tb.ANATOMY_EXAM_TEST_FEEDBACK_BY_SIGNATURE,
        legacy_explanations=tb.ANATOMY_EXAM_TEST_EXPLANATIONS,
        legacy_explanations_by_signature=tb.ANATOMY_EXAM_LEGACY_EXPLANATIONS_BY_SIGNATURE,
    )
    return {'correct': body.selected_index == correct_index, 'correct_index': correct_index,
            'correct_letter': question['correct'], 'correct_text': question['options'][question['correct']],
            'explanation': feedback['correct_explanation'],
            'wrong_explanation': feedback['wrong_explanation'],
            'correct_explanation': feedback['correct_explanation'],
            'source_warning': feedback['source_warning']}


@router.get('/mistakes')
async def mistakes(user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    return await asyncio.to_thread(
        learning.get_anatomy_mistakes, user_id, tb.ANATOMY_EXAM_BANK_VERSION
    )


@router.get('/ratings/{kind}')
async def ratings(kind: str, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    if kind not in {'part', 'flash'}:
        raise HTTPException(status_code=404, detail='Рейтинг не найден')
    from services.anatomy_sync import scores
    result = await asyncio.to_thread(scores, tb, kind, user_id)
    def order(item):
        row = item[1]
        if kind == 'part':
            return row['correct'], row['correct']/row['total'] if row['total'] else 0
        return row['best_correct']/row['best_total'] if row['best_total'] else 0, row['best_correct']
    ranked = sorted(result.items(), key=order, reverse=True)
    own_rank = next((i+1 for i, (uid, _) in enumerate(ranked) if uid == str(user_id)), None)
    score_fields = ('correct', 'total') if kind == 'part' else ('best_correct', 'best_total')
    return {
        'own_rank': own_rank,
        'entries': [
            {'rank': i + 1, 'name': tb.donor_display_name(uid),
             **{field: row.get(field, 0) for field in (*score_fields, 'attempts')}}
            for i, (uid, row) in enumerate(ranked[:100])
        ],
    }
