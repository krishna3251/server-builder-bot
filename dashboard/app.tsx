import { useState, useEffect } from "react";
import { createRoot } from "react-dom/client";

type Index = { guilds: Record<string,string>, catalog: Record<string,string> };
type Item = { id:string, name:string, kind:string, parent:string|null, position:number };
type Snapshot = { timestamp:string, resources:Item[] };
type Draft = {server_name?:string, roles?:{name:string}[], categories?:{
  name:string, channels?:{name:string, type?:string}[]
}[]};
type Job = {status:string, receipts?:number, operations?:number};

class AccessExpired extends Error {}

async function api<T>(path:string, body?:unknown):Promise<T> {
  const response = await fetch("/api/"+path, body === undefined ? {} :
    {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  if (response.status===401 || response.status===403) {
    throw new AccessExpired("Check server access or sign in again in a new tab.");
  }
  if (!response.ok) throw Error((await response.json()).detail || "Request failed");
  return response.json();
}

function Editor({catalog}:{catalog:Index["catalog"]}) {
  const [draft,setDraft]=useState<Draft>({});
  const [problem,setProblem]=useState("");
  const [busy,setBusy]=useState(false);
  function edit(fn:(copy:Draft)=>void) {
    const copy=structuredClone(draft); fn(copy); setDraft(copy); setProblem("");
  }
  async function download() {
    setBusy(true);
    try {
      const valid=await api<Draft>("validate",draft);
      const url=URL.createObjectURL(new Blob([JSON.stringify(valid,null,2)],{type:"application/json"}));
      const link=document.createElement("a"); link.href=url; link.download="layout.json"; link.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    } catch(e){setProblem(String(e))} finally {setBusy(false)}
  }
  return <section><h2>Draft editor</h2>
    <small>Edits stay in this tab. Download your plan and review it with /server_diff.</small>
    <fieldset disabled={busy}>
      <label className="mt-4">Start a new draft
        <select value="" onChange={async e=>{
          const key=e.target.value; if(!key)return;
          if(Object.keys(draft).length && !confirm("Replace this draft?"))return;
          setBusy(true);
          try {setDraft(await api<Draft>("catalog/"+key)); setProblem("")}
          catch(e){setProblem(String(e))} finally{setBusy(false)}
        }}><option value="">Choose a layout</option>
        {Object.entries(catalog).map(([id,title])=><option key={id} value={id}>{title}</option>)}</select></label>
      <label>Server name<input value={draft.server_name??""} maxLength={100}
        onChange={e=>edit(d=>{if(e.target.value)d.server_name=e.target.value;else delete d.server_name})}/></label>
      <div className="max-h-96 overflow-auto my-3">
        {draft.categories?.map((cat,i)=><div key={i} className="bg-slate-50 rounded-lg p-3 mb-2">
          <label>Category {i+1}<input maxLength={100} value={cat.name} onChange={e=>edit(d=>d.categories![i].name=e.target.value)}/></label>
          {cat.channels?.map((ch,j)=><div key={j} className="flex gap-2 items-center">
            <span className="text-slate-500">{ch.type==="voice"?"♫":"#"}</span>
            <input aria-label={"Channel "+(j+1)} value={ch.name} maxLength={100} onChange={e=>edit(d=>d.categories![i].channels![j].name=e.target.value)}/>
            <button aria-label={"Remove "+ch.name} onClick={()=>edit(d=>d.categories![i].channels!.splice(j,1))}>×</button>
          </div>)}
          <button onClick={()=>edit(d=>(d.categories![i].channels??=[]).push({name:"new-channel",type:"text"}))}>+ Channel</button>
        </div>)}
      </div>
      <div className="flex gap-2 flex-wrap"><button onClick={()=>edit(d=>(d.categories??=[]).push({name:"New category",channels:[]}))}>+ Category</button>
      <button className="accent" onClick={download}>Validate &amp; download</button></div>
    </fieldset>
    <p role="alert" className="text-red-700 text-sm">{problem}</p>
    <details className="mt-4 text-sm"><summary>Review roles and permissions</summary><pre className="overflow-auto max-h-72 text-xs">{JSON.stringify(draft,null,2)}</pre></details>
  </section>
}

function Server({id,catalog}:{id:string,catalog:Index["catalog"]}) {
  const [expired,setExpired]=useState(false);
  const [data,setData]=useState<Snapshot>();
  const [job,setJob]=useState<Job>();
  const [error,setError]=useState("");
  const [role,setRole]=useState("");
  const [room,setRoom]=useState("");
  const [result,setResult]=useState("");
  const path="guilds/"+id;
  useEffect(()=>{
    let current=true;
    if(expired)return;
    const fail=(e:unknown)=>{
      if(!current)return;
      if(e instanceof AccessExpired){
        setExpired(true); setData(undefined); setRoom(""); setRole(""); setResult(""); setJob(undefined);
      }
    };
    api<Snapshot>(path).then(d=>{if(current)setData(d)}).catch(e=>{if(current)setError(String(e));fail(e)});
    const check=()=>api<Job>(path+"/progress").then(d=>{if(current)setJob(d)})
      .catch(e=>{if(current)setJob(undefined);fail(e)});
    check(); const timer=setInterval(check,15000);
    return ()=>{current=false;clearInterval(timer)};
  },[id,expired]);
  useEffect(()=>{
    let current=true; setResult("");
    if(room)api<Record<string,boolean>>(path+"/simulate?channel="+room+"&roles="+role)
      .then(values=>{if(current)setResult(Object.entries(values).map(([key,v])=>key+" "+(v?"yes":"no")).join(" · "))})
      .catch(()=>{if(current)setResult("Simulation unavailable")});
    return ()=>{current=false};
  },[room,role,id]);
  const items=(expired?[]:data?.resources??[]).slice().sort((a,b)=>a.position-b.position);
  const channels=items.filter(r=>["text","voice","stage","forum","news"].includes(r.kind));
  return <>{expired&&<p role="alert">Access expired. Your draft is still in this tab.{" "}
    <a href="/login" target="_blank" rel="noopener noreferrer">Sign in in a new tab</a>{" "}
    <button onClick={()=>{setError("");setExpired(false)}}>Retry access</button></p>}
    <div className="mb-5 text-sm text-slate-600" role="status">Last build · {job?.status??"Unavailable"}
    {job?.operations? " · "+job.receipts+" creation receipts / "+job.operations+" planned operations":""}</div>
    <div className="grid gap-5 lg:grid-cols-[1fr_1.25fr_1fr] items-start">
    <section><h2>Saved layout</h2><small>{expired?"Sign in to view":data?new Date(data.timestamp).toLocaleString():error||"Loading…"}</small>
      <div className="max-h-[32rem] overflow-auto break-words">
      {[{id:"",name:"Uncategorized"},...items.filter(r=>r.kind==="category")].map(cat=>{
        const children=channels.filter(r=>(r.parent??"")===cat.id);
        return (children.length>0 || cat.id) && <div key={cat.id}><h3 className="eyebrow mt-5 mb-1">{cat.name}</h3>
        {children.map(c=><button key={c.id} onClick={()=>setRoom(c.id)} className="text-left border-0 w-full font-normal"># {c.name}</button>)}</div>
      })}</div>
    </section>
    <Editor catalog={catalog}/>
    <section><h2>Role simulator</h2><small>Saved permissions only. Member overrides, timeouts and other roles can change actual access.</small>
    <label className="mt-4">Channel<select value={room} onChange={e=>setRoom(e.target.value)}><option value="">Choose a channel</option>
      {channels.map(c=><option key={c.id} value={c.id}>{items.find(i=>i.id===c.parent)?.name} / {c.name}</option>)}</select></label>
    <label>Role<select value={role} onChange={e=>setRole(e.target.value)}><option value="">@everyone</option>
      {items.filter(r=>r.kind==="role").map(r=><option key={r.id} value={r.id}>{r.name}</option>)}</select></label>
    {result&&<p className="bg-indigo-50 text-indigo-900 rounded-lg mt-4 p-3 text-sm" aria-live="polite">{result}</p>}</section>
    </div></>
}

function App(){
  const [index,setIndex]=useState<Index>();
  const [id,setId]=useState("");
  const [login,setLogin]=useState(false);
  useEffect(()=>{fetch("/api/guilds").then(async r=>{
    if(!r.ok)throw Error();const result:Index=await r.json();
    setIndex(result);setId(Object.keys(result.guilds)[0]??"");
  }).catch(()=>setLogin(true))},[]);
  return <main className="max-w-7xl mx-auto p-5 sm:p-10">
    <div className="flex justify-between items-center"><span className="eyebrow">Server Builder</span>
    {index&&<form method="post" action="/logout"><button>Sign out</button></form>}</div>
    <h1 className="text-3xl font-bold tracking-tight mt-6 mb-4">Layout review</h1>
    {login?<a href="/login" className="accent">Sign in with Discord</a>:!index?"Loading…":!id?"No administrator access found.":
      <><label className="block max-w-sm">Server<select value={id} onChange={e=>setId(e.target.value)}>
        {Object.entries(index.guilds).map(([key,title])=><option key={key} value={key}>{title}</option>)}
      </select></label><Server key={id} id={id} catalog={index.catalog}/></>}
  </main>
}
createRoot(document.getElementById("root")!).render(<App/>);
