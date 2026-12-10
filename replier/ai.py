"""Write one short, friendly reply to a viewer comment with GitHub Models (free with the workflow's GITHUB_TOKEN).

Returns the reply text; "" when the comment should not get a reply (spam, links, insults, empty emoji, a reply
would add nothing); None when the model is not reachable right now (try again on a later run). Never raises.
"""
import json
import os
import re
import urllib.request

API = "https://models.github.ai/inference/chat/completions"
MODEL = os.environ.get("AI_MODEL", "openai/gpt-4.1-mini")

CONTEXT = {
    "excel": "قناة «تك عالماشي» (أسرار Excel): ألعاب وحيل مدهشة مبنيّة داخل Excel، والملفات مجانيّة "
             "ورابطها في الردود لمن يكتب «أريده». وسلسلة للأهل عن أمان الأطفال على الإنترنت.",
    "horror": "قناة رعب قصيرة (Horror shorts): قصص رعب قصيرة بالعربيّة، منها مسلسل «دفتر الجارة» "
              "عن دفتر ليلى الذي يكتب ما سيحدث غدًا. لا تحرق أحداث الحلقات القادمة.",
    "instagram": "حساب «تك عالماشي» على إنستغرام: ألعاب وحيل داخل Excel وقصص قصيرة.",
    "facebook": "صفحة «تك عالماشي» على فيسبوك: ألعاب وحيل داخل Excel وقصص قصيرة.",
}

SYSTEM = (
    "أنت صاحب القناة وتردّ على تعليقات المشاهدين. {ctx}\n"
    "القواعد:\n"
    "- ردّ واحد قصير جدًّا (جملة أو جملتان، أقل من 25 كلمة)، دافئ وطبيعي كإنسان، بلهجة المعلِّق ولغته.\n"
    "- لا روابط، لا أرقام هواتف، لا وعود بمواعيد، لا معلومات شخصيّة، لا طلب متابعة مُلِحّ.\n"
    "- إن سأل عن حلقة قادمة: شوِّقه بلا تفاصيل. إن انتقد: اشكره بهدوء. إن طلب قصّة/فكرة: اشكره وقل إنك سجّلتها.\n"
    "- اكتب SKIP فقط (بلا أي شيء آخر) إذا كان التعليق سبامًا، إعلانًا، رابطًا، شتيمة، محتوى جنسيًّا، "
    "أو رموزًا بلا معنى، أو إذا كان الرد لا يضيف شيئًا.\n"
    "عنوان الفيديو: {title}"
)

BAD = re.compile(r"https?://|www\.|@\w|\+?\d[\d\s-]{7,}", re.IGNORECASE)


def write_reply(comment: str, title: str, channel: str) -> str | None:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("MODELS_TOKEN")
    text = (comment or "").strip()
    if not token:
        return None
    if not text or len(text) > 1500 or BAD.search(text):
        return ""
    body = {
        "model": MODEL,
        "temperature": 0.7,
        "max_tokens": 120,
        "messages": [
            {"role": "system", "content": SYSTEM.format(ctx=CONTEXT.get(channel, CONTEXT["excel"]), title=title or "")},
            {"role": "user", "content": text},
        ],
    }
    req = urllib.request.Request(
        API, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            out = json.loads(r.read())["choices"][0]["message"]["content"].strip()
    except Exception as err:  # rate limit, outage: stay quiet this time
        print(f"::warning::AI reply not available: {str(err)[:120]}")
        return None
    out = out.strip().strip('"«»').strip()
    if not out or out.upper().startswith("SKIP") or BAD.search(out) or len(out) > 280:
        return ""
    return out
