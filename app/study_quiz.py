"""Versioned quiz files and the answer context sent to the main Study Buddy."""

import json
import unicodedata


QUESTION_TYPES = ('single', 'multiple', 'fill', 'short')
QUIZ_LIMIT = 256 * 1024


def read_quiz(path):
    if not 0 < path.stat().st_size <= QUIZ_LIMIT:
        raise ValueError('Invalid quiz size')
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or type(data.get('version', 1)) is not int or data.get('version', 1) != 1:
        raise ValueError('Unsupported quiz format')
    entries = data.get('questions')
    if not isinstance(entries, list) or not 1 <= len(entries) <= 24:
        raise ValueError('Invalid question count')

    def label(value, limit):
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError('Invalid quiz text')
        return value.strip()

    questions = []
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError('Invalid quiz question')
        options, answers = item.get('options'), item.get('answers')
        kind = item.get('type')
        if kind is None and isinstance(answers, list):
            # The previous preview inferred the question type from its answers.
            kind = 'multiple' if len(answers) > 1 else 'single'
        question = {'type': kind, 'question': label(item.get('question'), 2000),
                    'explanation': label(item.get('explanation'), 3000)}
        if kind in ('single', 'multiple'):
            if not isinstance(options, list) or not 2 <= len(options) <= 6:
                raise ValueError('Invalid quiz options')
            if (not isinstance(answers, list) or not answers
                    or any(type(index) is not int or not 0 <= index < len(options) for index in answers)
                    or len(set(answers)) != len(answers)
                    or (kind == 'single' and len(answers) != 1)
                    or (kind == 'multiple' and len(answers) < 2)):
                raise ValueError('Invalid correct answers')
            explanations = item.get('optionExplanations')
            if explanations is not None:
                if not isinstance(explanations, list) or len(explanations) != len(options):
                    raise ValueError('Invalid option explanations')
                question['optionExplanations'] = [label(value, 1500) for value in explanations]
            question.update(options=[label(option, 600) for option in options], answers=sorted(answers))
        elif kind in ('fill', 'short'):
            question['answer'] = label(item.get('answer'), 1500)
            alternatives = item.get('alternatives', [])
            if not isinstance(alternatives, list) or len(alternatives) > 8:
                raise ValueError('Invalid alternative answers')
            question['alternatives'] = [label(value, 1500) for value in alternatives]
        else:
            raise ValueError('Unsupported quiz question type')
        image = item.get('imageSource')
        if image is not None:
            question['imageSource'] = label(image, 120)
        questions.append(question)
    return {'title': label(data.get('title'), 140), 'questions': questions}


def answer_matches(question, answer):
    def normalize(value):
        return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())
    return normalize(answer) in {normalize(value) for value in [question['answer'], *question['alternatives']]}


def explain_prompt(title, question, selected, response, english=False):
    text = question['question']
    if question['type'] in ('single', 'multiple'):
        options = question['options']
        chosen = set(selected)
        correct = set(question['answers'])
        groups = (chosen & correct, correct - chosen, chosen - correct)
        headings = ('The correct answers I selected:', 'Correct answers I missed:', 'Incorrect answers I selected:') if english else (
            '我选对的答案是：', '我漏选的正确答案是：', '我错选的答案是：')
        details = '\n\n'.join(heading + '\n\n' +
                              ('\n'.join(f'- “{options[index]}”' for index in sorted(indices))
                               if indices else '(None)' if english else '（无）')
                              for heading, indices in zip(headings, groups))
    else:
        details = (f'My answer: {response}\n\nReference answer: {question["answer"]}' if english
                   else f'我的答案：{response}\n\n参考答案：{question["answer"]}')
    if english:
        return f'I encountered this question in “{title}”:\n\n“{text}”\n\n{details}\n\nPlease explain my answer and where it can be improved.'
    return f'我在做《{title}》时遇到了这个问题：“{text}”\n\n{details}\n\n请解释我的答案哪里有问题，以及应该怎么理解。'
