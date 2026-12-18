import os, sys, types, json, time
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
for name,attrs in {"jarvis.audio_io":["TeammateAudioBuffer"],"jarvis.tts":["JarvisSpeaker"]}.items():
    m=types.ModuleType(name)
    for a in attrs: setattr(m,a,type(a,(),{}))
    sys.modules[name]=m
import httpx
from jarvis import brain as B
from jarvis.state import JarvisState
os.environ["GROQ_API_KEY"]="gsk_test"; os.environ["GEMINI_API_KEY"]="AIzaTEST"
os.environ.pop("GEMINI_MODELS",None)
os.environ.pop("LLM_PROVIDER",None)

def make(handler):
    st=JarvisState()
    br=B.JarvisBrain(st,None,None)
    br._http=httpx.Client(transport=httpx.MockTransport(handler))
    return br

def ok(text): return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps({"reply":text,"commands":[]},ensure_ascii=False)}}]})
calls=[]
def ask(br): return br._ask_llm("что собрать",None,True,{"hero":"x"})

# 1: top gemini model rate-limited with retryDelay -> next gemini model answers; 2nd call skips cooled model
def h1(req):
    body=json.loads(req.content); calls.append(body["model"])
    if body["model"]=="gemini-3.5-flash":
        return httpx.Response(429,json={"error":{"message":"quota","details":[{"retryDelay":"36s"}]}},text='{"error":{"details":[{"retryDelay": "36s"}]}}')
    return ok("ответ "+body["model"])
br=make(h1)
r=ask(br); assert r["reply"]=="ответ gemini-3.5-flash-lite", r
assert calls==["gemini-3.5-flash","gemini-3.5-flash-lite"], calls
calls.clear(); r=ask(br)
assert calls==["gemini-3.5-flash-lite"], calls
assert 30<br._model_cooldowns["gemini-3.5-flash"]-time.monotonic()<=36.5
print("1 ok: 429 -> next model, cooldown honored")

# 2: 400 on reasoning_effort -> retried without it on same model
calls.clear(); seen=[]
def h2(req):
    b=json.loads(req.content); seen.append(sorted(k for k in b if k in("reasoning_effort","response_format","temperature")))
    if "reasoning_effort" in b: return httpx.Response(400,text="Unknown field reasoning_effort")
    return ok("ок")
br=make(h2); r=ask(br); assert r["reply"]=="ок"
assert seen[0]==["reasoning_effort","response_format"] and seen[1]==["response_format"], seen
assert "temperature" not in seen[0]
print("2 ok: payload ladder, no temperature for gemini")

# 3: region block -> gemini provider cooled, falls to Groq at once with a single gemini request
calls.clear()
def h3(req):
    b=json.loads(req.content); calls.append(req.url.host+":"+b["model"])
    if "generativelanguage" in req.url.host:
        return httpx.Response(400,text='{"error":{"message":"User location is not supported for the API use."}}')
    return ok("через groq")
br=make(h3); r=ask(br)
assert r["reply"]=="через groq" and calls==["generativelanguage.googleapis.com:gemini-3.5-flash","api.groq.com:openai/gpt-oss-120b"], calls
calls.clear(); ask(br); assert calls==["api.groq.com:openai/gpt-oss-120b"], calls
print("3 ok: region block -> Groq, gemini skipped afterwards")

# 4: 404 model name -> skipped permanently, next one answers
calls.clear()
def h4(req):
    b=json.loads(req.content); calls.append(b["model"])
    if b["model"]!="gemini-3.1-flash-lite": return httpx.Response(404,text="model not found")
    return ok("третья")
br=make(h4); r=ask(br); assert r["reply"]=="третья"; calls.clear(); ask(br); assert calls==["gemini-3.1-flash-lite"], calls
print("4 ok: 404 models skipped for session")

# 5: everything 429 -> friendly limits message
br=make(lambda req: httpx.Response(429,text="rate limit, try again in 7.5s",headers={"retry-after":"8"}))
r=ask(br); assert "лимиты" in r["reply"], r
print("5 ok: all rate limited -> limits message")

# 6: LLM_PROVIDER=groq puts Groq first; no gemini key -> only groq
os.environ["LLM_PROVIDER"]="groq"; br=make(lambda r: ok("x")); ch=br._build_chain(); assert ch[0][0]=="groq", ch[0]
os.environ.pop("LLM_PROVIDER"); os.environ["GEMINI_API_KEY"]=""; ch=br._build_chain(); assert {c[0] for c in ch}=={"groq"}
os.environ["GEMINI_API_KEY"]="AIzaTEST"; print("6 ok: provider order")

# 7: parser
p=B.JarvisBrain._parse_json_reply
assert p('{"reply": "Сэр, берите BKB", "commands": []}')["reply"]=="Сэр, берите BKB"
assert p('{"reply": "Сэр, берите BKB и ещё что-то неза')["reply"].startswith("Сэр, берите BKB")
assert p('{"reply": "a", "commands": [{"action":"cancel"}')["reply"]=="a"
assert p('{"foo": ')  is None
assert p("просто текст")["reply"]=="просто текст"
assert p("```json\n{\"reply\":\"x\",\"commands\":[]}\n```")["reply"]=="x"
print("7 ok: parser incl. truncated JSON")
