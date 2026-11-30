"""Typo robustness check against the running API.

Takes the entity, specific and aspect queries of a test set, puts one character edit (delete,
swap or substitute, fixed seed) into one word of at least four letters, and reports Recall@10.

Run:  be/.venv/bin/python be/src/imgsearch/eval/typos.py
"""
import json, random, httpx, collections
from imgsearch import config
T=[json.loads(l) for l in open(config.EVAL / "testset_v2.jsonl",encoding="utf-8")]
rng=random.Random(7)
def typo(q):
    w=q.split(); idx=[i for i,x in enumerate(w) if len(x)>=4 and x.isalpha()]
    if not idx: return None
    i=rng.choice(idx); x=w[i]; p=rng.randrange(1,len(x)-1); kind=rng.choice("dst")
    if kind=="d": x=x[:p]+x[p+1:]
    elif kind=="s": x=x[:p]+x[p+1]+x[p]+x[p+2:]
    else: x=x[:p]+rng.choice("abcdeghiklmnopqrstuvxy")+x[p+1:]
    w[i]=x; return " ".join(w)
c=httpx.Client(timeout=30, headers=config.api_headers()); res=collections.defaultdict(list); ex=[]
for t in T:
    if t["type"] not in ("entity","specific","aspect"): continue
    q=typo(t["query"])
    if not q or q==t["query"]: continue
    ids=[h["image_id"] for h in c.get("http://127.0.0.1:8100/search",params={"q":q,"k":10}).json()["hits"]]
    r=len(set(ids)&set(t["relevant"]))/min(10,len(t["relevant"])); res[t["type"]].append(r)
    if r<0.5 and len(ex)<12: ex.append((round(r,2),t["query"],q))
for k,v in res.items(): print(k,len(v),round(sum(v)/len(v),3))
allv=[x for v in res.values() for x in v]; print("ALL",len(allv),round(sum(allv)/len(allv),3))
for e in ex: print(e)
