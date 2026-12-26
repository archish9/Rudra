"""Per-replay reviewer numbers from each copy's debug log. argv: tags (default base new1 new2 new3 new4)."""
import json,sys,glob,os
AB=os.environ.get("AB",os.path.expanduser("~/rudra-ab"))
for tag in (sys.argv[1:] or ["base","new1","new2","new3","new4"]):
    for p in ("ultra-r0-run0","ultra-r1-run0","ultra-r2-run0","ia-ultra","ia-full"):
        d=f"{AB}/rv-{tag}-{p}/.rudra/run/logs"
        fs=sorted(glob.glob(d+"/debug-*.jsonl"),key=os.path.getmtime)
        if not fs: print(tag,p,"no debug log"); continue
        f=fs[-1]
        calls=[];done=None;guards=[]
        for line in open(f):
            try:r=json.loads(line)
            except Exception: continue
            if r.get("role")!="reviewer": continue
            k=r.get("kind")
            if k=="model_call": calls.append(r)
            elif k=="subagent_done": done=r
            elif k=="notice" and r.get("name") in ("guard","truncated","summary-cutoff"): guards.append(r["name"])
        own=[c for c in calls if not c.get("summary")]
        summ=[c for c in calls if c.get("summary")]
        tr=sum(1 for c in own if c.get("truncated"))
        mx=max((c.get("seconds",0) for c in own),default=0)
        out=sum(c.get("output_tokens") or 0 for c in own)
        rv=sorted(glob.glob(d+"/review-*.md"),key=os.path.getmtime)
        txt=open(rv[-1]).read() if rv else ""
        inc="incomplete" if "Review incomplete:" in txt else ""
        print(f"{tag:4} {p:14} calls={len(own):2} summ={len(summ)} trunc={tr} maxcall={mx:7.1f}s out={out:5} sub_s={done and done.get('seconds')} tools={done and done.get('tool_calls')} halt={done and done.get('halted')!r} {inc} reviewlen={len(txt)} guards={guards}")
