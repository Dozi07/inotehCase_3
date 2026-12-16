import {useEffect,useState} from "react";
import {api,formatTime,systemShort,num,type Catalog,type Upload,type RunDetail,type Issue,type SystemKey} from "./api";

type EventRow={id:number,at:string,actor:string,action:string,ordinal:number,note:string,run_id:string};
type Group={rule_id:string,n:number,level:string};
type Overview={
 actor:string, totals:{status:string,n:number}[], days:{day:string,n:number}[],quality:{state:string,n:number}[],
 common:Group[], slow:{name:string,ms:number}[],events:EventRow[],
 schedules:{system_key:SystemKey,minutes:number,due:string}[],
 recent:{run_id:string,status:string,created_at:string,system_key:SystemKey|null}[],systems:{system_key:SystemKey,run_id:string,status:string,created_at:string}[]
};
const states:Record<string,string>={running:"В работе",completed:"Завершено",failed:"Сбой",queued:"В очереди",cancelled:"Отменено",errors:"С ошибками",warnings:"С предупреждениями",passed:"Без замечаний"};
function Log({events}:{events:EventRow[]}) {
 return <details><summary>Журнал событий · {events.length}</summary><div className="table-scroll"><table><tbody>{events.map(e=><tr key={e.id}>
 <td>{formatTime(e.at)}</td><td>{e.actor}</td><td>{e.ordinal && "№"+e.ordinal+" "}{e.action}</td><td>{e.note}<small>{e.run_id && <a href={"/operations/"+e.run_id}>{e.run_id}</a>}</small></td>
 </tr>)}</tbody></table></div></details>
}
export function Dashboard(){
 const [data,set]=useState<Overview>(),[services,health]=useState<Record<string,boolean>>({}),[error,fail]=useState("");
 const refresh=()=>Promise.all([api<Overview>("/dashboard").then(set),api<Record<string,boolean>>("/services").then(health)]).catch(e=>fail(e.message));
 useEffect(()=>{void refresh();const t=setInterval(refresh,5000);return ()=>clearInterval(t)},[]);
 if(!data)return <p>{error||"Загрузка сводки…"}</p>;
 const total=data.totals.reduce((n,x)=>n+x.n,0);
 return <><div className="page-heading"><div><h1>Обзор процессов</h1><p>Рыночный риск · демонстрационные расчёты · {data.actor}</p></div><a className="button primary" href="/files">Запустить проверку →</a></div>
 {error&&<p role="alert">{error}</p>}
 <div className="cards">{["all","completed","failed","running","queued"].map(k=><div key={k} className="panel box">{states[k]||"Всего операций"}<h1>{num(k==="all"?total:data.totals.find(x=>x.status===k)?.n??0)}</h1></div>)}</div>
 <div className="cards">{(["limits","prudential_risk"] as const).map(key=>{
 const run=data.systems.find(x=>x.system_key===key),schedule=data.schedules.find(x=>x.system_key===key),service=key==="limits"?"limits-service":"prudential-service";
 return <section key={key} className="panel box"><h2>{systemShort[key]}</h2>
 <p className={"badge "+(services[service]?"good":"bad")}>{service} · {services[service]?"доступен":"нет связи"}</p>
 <p>{run?<a href={"/operations/"+run.run_id}>{states[run.status]} · {formatTime(run.created_at)} ↗</a>:"Запусков пока нет"}</p>
 {data.actor!=="viewer"&&<label>Последние версии · <select aria-label={"Расписание "+key} value={schedule?.minutes??0} onChange={async e=>{
 try{await api("/schedules/"+key+"?minutes="+e.target.value,{method:"POST"});await refresh()}catch(e){fail(String(e))}}}>
 <option value="0">Вручную</option><option value="15">Каждые 15 мин</option><option value="60">Каждый час</option><option value="1440">Каждые сутки</option></select></label>}
 {schedule&&<p>Следующий запуск {formatTime(schedule.due)}</p>}</section>})}</div>
 <div className="cards"><section className="panel box"><h2>Запуски за 7 дней</h2>{data.days.map(x=><p key={x.day}>{x.day} <progress value={x.n} max={Math.max(...data.days.map(d=>d.n))}/> {x.n}</p>)}</section>
 <section className="panel box"><h2>Качество завершённых проверок</h2>{data.quality.map(x=><p key={x.state}>{states[x.state]} · <b>{x.n}</b></p>)}</section></div>
 <div className="cards"><section className="panel box"><h2>Частые замечания</h2>{data.common.map(x=><p key={x.rule_id}>{x.rule_id} · <b>{x.n}</b></p>)}</section>
 <section className="panel box"><h2>Среднее время этапов</h2>{data.slow.map(x=><p key={x.name}>{x.name} · <b>{x.ms} мс</b></p>)}</section></div>
 <section className="panel box"><h2>Последние операции</h2>{data.recent.map(r=><p key={r.run_id}><a href={"/operations/"+r.run_id}>{formatTime(r.created_at)} · {r.system_key?systemShort[r.system_key]:"Файл"} · {states[r.status]} · {r.run_id.slice(0,8)} ↗</a></p>)}</section>
 <section className="panel box"><Log events={data.events}/></section></>
}

export function Dictionary({catalog}:{catalog:Catalog}){
 const [q,set]=useState("");
 return <><h1>Правила строк · {catalog.rules_version}</h1><input placeholder="Код, поле или причина" value={q} onChange={e=>set(e.target.value)}/>
 {catalog.items.map(d=>{const rules=d.rules.filter(r=>JSON.stringify(r).toLowerCase().includes(q.toLowerCase()));
 return rules.length>0&&<details className="panel box" key={d.dataset_key}><summary>{d.title} · {rules.length}</summary>
 {rules.map(r=><p key={r.rule_id}><b>{r.rule_id}</b> · {r.level==="error"?"Ошибка":"Предупреждение"}<br/>{r.fields.join(", ")} · {r.condition}<br/>{r.reason}</p>)}</details>})}</>
}

type Column={empty:number,distinct:number,repeats:number,fill:number,low:string,high:string,violations:number}
type Profile={rows:number,columns:number,name:string,fields:Record<string,Column>,empty:number,errors:number,warnings:number};
export function Profiles(){
 const [files,setFiles]=useState<Upload[]>([]),[id,setId]=useState(""),[compare,against]=useState(""),[result,set]=useState<{current:Profile,previous?:Profile,alerts:string[]}>(),[error,fail]=useState("");
 useEffect(()=>{api<{items:Upload[]}>("/uploads").then(x=>{setFiles(x.items);setId(x.items[0]?.upload_id||"")}).catch(e=>fail(e.message))},[]);
 useEffect(()=>{let active=true;set(undefined);if(id)api<NonNullable<typeof result>>("/profile/"+id+(compare?"?compare="+compare:"")).then(x=>{if(active){set(x);fail("")}}).catch(e=>{if(active)fail(e.message)});return ()=>{active=false}},[id,compare]);
 const options=(xs:Upload[])=>xs.map(f=><option key={f.upload_id} value={f.upload_id}>{f.filename} · {formatTime(f.imported_at)} · {f.sha256.slice(0,6)}</option>);
 const old=result?.previous;
 return <><h1>Профили и версии</h1><section className="panel box"><label className="field">Основной файл<select value={id} onChange={e=>{setId(e.target.value);against("")}}>{options(files)}</select></label>
 <label className="field">Сравнить с<select value={compare} onChange={e=>against(e.target.value)}><option value="">Предыдущая загрузка этого типа</option>{options(files.filter(f=>f.upload_id!==id&&f.dataset_key===files.find(x=>x.upload_id===id)?.dataset_key))}</select></label></section>
 {error||(!result?(id?"Расчёт профиля…":"Выберите загруженный файл"):<>
 <section className="panel box"><h2>{old?"Сравнение с "+old.name+" → текущая версия":"Одна версия"}</h2><p>Ошибки и предупреждения по действующим построчным правилам. Диапазон для текста лексикографический.</p>
 {(["rows","columns","empty","errors","warnings"] as const).map((k,i)=><p key={k}>{["Строки","Колонки","Пустые ячейки","Ошибки","Предупреждения"][i]} · {old&&old[k]+" → "}<b>{result.current[k]}</b></p>)}
 {result.alerts.map(x=><p key={x} className="badge warn">{x}</p>)}</section>
 <section className="panel table-scroll"><table><thead><tr>{["Поле","Заполнено","Было","Пусто","Различных","Повторов","Мин.","Макс.","Нарушений"].map(x=><th key={x}>{x}</th>)}</tr></thead>
 <tbody>{Object.entries(result.current.fields).sort((a,b)=>a[1].fill-b[1].fill).map(([k,c])=><tr key={k}><td>{k}</td><td>{c.fill}%</td><td>{old?.fields[k]?.fill??"—"}</td><td>{c.empty}</td><td>{c.distinct}</td><td>{c.repeats}</td><td>{c.low}</td><td>{c.high}</td><td>{c.violations}</td></tr>)}</tbody></table></section></>)}</>
}

export function Flow({run,filter}:{run:RunDetail,filter:(code:string)=>void}){
 const [step,open]=useState(0),[busy,set]=useState(false),[error,fail]=useState("");
 const selected=run.steps.find(s=>s.ordinal===step);
 const pct=run.status==="completed"?100:Math.round(100*run.steps.filter(s=>["completed","skipped"].includes(s.status)&&s.ended_at).length/run.steps.length);
 async function action(name:string){
 set(true);
 try{const r=await api<{run_id:string}>("/checks/"+run.run_id+"/control/"+name,{method:"POST"});location.assign("/operations/"+r.run_id)}
 catch(e){fail(String(e));set(false)}
 }
 const active=["queued","running"].includes(run.status);
 return <section className="panel box">
 <div className="tools"><h2>Ход выполнения · {pct}%</h2><progress max="100" value={pct}/>
 {run.status==="failed"&&<button disabled={busy} className="button primary" onClick={()=>action("retry")}>Повторить шаг</button>}
 {active?<button className="button secondary" disabled={busy||run.events.some(e=>e.action==="Отмена")} onClick={()=>action("cancel")}>Остановить после шага</button>:<>
 <button className="button secondary" disabled={busy} onClick={()=>action("restart")}>Перезапустить процесс</button>
 <a className="button secondary" href={"/api/export/"+run.run_id}>Excel</a>
 <a className="button secondary" href={"/api/print/"+run.run_id} target="_blank" rel="noreferrer">Печать / PDF</a></>}
 </div>{error&&<p>{error}</p>}
 <div className="flow">{run.steps.map(s=><button key={s.ordinal} className={s.status} aria-pressed={s.ordinal===step} onClick={()=>open(step===s.ordinal?0:s.ordinal)}>
 <small>0{s.ordinal} · {states[s.status]||"Пропуск"}</small>{s.name}</button>)}</div>
 {selected&&<div className="inspection"><h2>{selected.name}</h2><p>Попыток шага · {run.events.filter(e=>e.action==="Начало"&&e.ordinal===step).length} · {selected.duration_ms??"—"} мс</p>
 <p>Исполнитель · {selected.name.startsWith("Имитация")?selected.name.split(" · ")[1]:"worker"}</p>
 <p>Вход · {step===run.steps.length?"Замечания и результаты шагов":step===5?"Группы и число строк из раскладки":step===4?"Закреплённые файлы и результаты проверок":"Закреплённые версии файлов"}</p>
 {run.events.filter(e=>e.ordinal===step).map(e=><p key={e.id}>{formatTime(e.at)} · {e.action} · {e.note}</p>)}
 <p>{selected.details.reason}</p>{selected.details.candidates?.map(c=><p key={c.rule_id}>{c.reason}</p>)}
 <details><summary>Выходные данные</summary><pre>{JSON.stringify(selected.details,null,2)}</pre></details></div>}
 <Log events={run.events}/>
 {run.groups.length>0&&<details><summary>Замечания по правилам · {run.groups.length}</summary><div className="tools">{run.groups.map(g=><button className="button secondary" key={g.rule_id+g.level} onClick={()=>filter(g.rule_id)}>{g.rule_id} · {g.n}</button>)}</div></details>}
 </section>
}

export function Trace({issue,run}:{issue:Issue,run:RunDetail}){
 const [row,set]=useState<Record<string,unknown>>(),[error,fail]=useState("");
 return <details onToggle={e=>{if(e.currentTarget.open&&!row&&issue.record_number)api<Record<string,unknown>>("/source/"+issue.upload_id+"/"+issue.record_number).then(set).catch(e=>fail(e.message))}}>
 <summary>Происхождение данных</summary>
 <p>{issue.dataset_key} → {issue.fields.map(f=>f.name).join(", ")||"набор данных"} → {issue.record_number?"чтение исходных значений и проверка строки":"проверка набора"} → {issue.rule_id} → {run.system_key?systemShort[run.system_key]:"отчёт файла"}</p>
 <p>{issue.rule_id.includes("MISSING_DATASET")?"Добавьте недостающую выгрузку и повторите запуск.":issue.rule_id.startsWith("LINK")?"Сверьте даты срезов и состав справочника.":"Сверьте "+(issue.fields.map(f=>f.name).join(", ")||"состав выгрузки")+" с первичным источником, затем загрузите исправленную версию."}</p>
 {error}{row&&<pre>{JSON.stringify(row,null,2)}</pre>}</details>
}
