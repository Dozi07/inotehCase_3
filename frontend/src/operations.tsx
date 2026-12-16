import {Flow,Trace} from "./overview";
import {useEffect, useState} from "react";
import {Activity, ArrowLeft, ArrowRight, CheckCircle2, ChevronLeft, ChevronRight, CircleAlert, Clock3, Copy, FileSpreadsheet, ListFilter, LoaderCircle} from "lucide-react";
import {api, elapsed, formatTime, num, systemShort, type Catalog, type Issue, type Run, type RunDetail, type Step} from "./api";

const labels: Record<string, string> = {
  cancelled:"Отменено",queued: "В очереди", running: "Выполняется", completed: "Завершено", failed: "Сбой", skipped: "Пропущено",
};

function Status({status}: {status: string}) {
  const color = status === "completed" ? "good" : status === "failed" ? "bad" : status === "running" ? "info" : "neutral";
  const Icon = status === "completed" ? CheckCircle2 : status === "failed" ? CircleAlert : status === "running" ? LoaderCircle : Clock3;
  return <span className={"badge " + color}><Icon size={14} className={status === "running" ? "spin" : ""}/>{labels[status] ?? status}</span>;
}

function quality(run: Run) {
  switch (run.summary.quality) {
    case "errors": return <span className="badge bad">Найдены ошибки</span>;
    case "warnings": return <span className="badge warn">Есть предупреждения</span>;
    case "passed": return <span className="badge good">Проверки пройдены</span>;
    default: return <span className="subtle">—</span>;
  }
}

function title(run: Run) {
  return run.system_key ? systemShort[run.system_key] : run.files[0]?.filename ?? "Проверка файла";
}

export function History({navigate}: {navigate: (url: string) => void}) {
  const [q,query]=useState(""),[day,date]=useState(""),[status,state]=useState("");
  const [results, setResults] = useState<{items: Run[]; total: number}>();
  const [page, setPage] = useState(1);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const response = await api<{items: Run[]; total: number}>("/checks?limit=20&offset=" + ((page - 1) * 20)+"&"+new URLSearchParams({q,day,status}));
        if (active) {setResults(response); setError("");}
      } catch (e) {if (active) setError((e as Error).message);}
    }
    void load();
    const timer = window.setInterval(load, 2500);
    return () => {active = false; window.clearInterval(timer);};
  }, [page,q,day,status]);
  return <>
    <div className="page-heading"><div><h1>Операции</h1><p>История проверок и их результаты.</p></div></div>
    {error && <div className="message error" role="alert"><CircleAlert size={18}/>{error}</div>}
    <div className="tools" onChange={()=>setPage(1)}><input placeholder="Начало UUID" value={q} onChange={e=>query(e.target.value)}/><input aria-label="Дата" type="date" value={day} onChange={e=>date(e.target.value)}/><select aria-label="Статус" value={status} onChange={e=>state(e.target.value)}><option value="">Все статусы</option>{Object.entries(labels).filter(([x])=>x!=="skipped").map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></div>
    <section className="panel">
      <div className="section-head"><div><h2>История операций</h2><p>{results ? "Всего операций " + num(results.total) : "Загрузка истории…"}</p></div></div>
      <div className="table-scroll"><table>
        <thead><tr><th>Объект проверки</th><th>Дата запуска</th><th>Статус</th><th>Итог качества</th><th className="right">Строки</th><th>Длительность</th><th aria-label="Открыть"/></tr></thead>
        <tbody>{results?.items.map(run => <tr key={run.run_id} className="click-row" onClick={() => navigate("/operations/" + run.run_id)}>
          <td><a href={"/operations/" + run.run_id} className="file-title" onClick={e => {e.preventDefault(); e.stopPropagation(); navigate("/operations/" + run.run_id);}}>
            <Activity size={17}/><span>{title(run)}<small className="mono">{run.run_id}</small></span></a></td>
          <td className="nowrap">{formatTime(run.created_at)}</td><td><Status status={run.status}/></td><td>{quality(run)}</td>
          <td className="right">{num(run.summary.rows)}</td><td>{elapsed(run.duration_ms)}</td><td><ArrowRight size={17} className="subtle"/></td>
        </tr>)}</tbody>
      </table></div>
      {results?.total === 0 && <div className="blank"><Activity size={25}/><strong>Операций пока нет</strong>
        <span>Запустите проверку на экране «Файлы».</span>
        <button className="button secondary" onClick={() => navigate("/files")}>Перейти к файлам <ArrowRight size={16}/></button></div>}
      {!!results?.total && <Pager total={results.total} size={20} page={page} change={setPage}/>}
    </section>
  </>;
}

export function Report({id, catalog, navigate}: {id: string; catalog: Catalog | null; navigate: (url: string) => void}) {
  const [run, setRun] = useState<RunDetail>();
  const [error, setError] = useState("");
  const [chosen,choose]=useState({code:""});
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    async function load() {
      try {
        const result = await api<RunDetail>("/checks/" + encodeURIComponent(id));
        if (!active) return;
        setRun(result);
        setError("");
        if (result.status === "queued" || result.status === "running") timer = window.setTimeout(load, 800);
      } catch (e) {
        if (active) {
          setError((e as Error).message);
          timer = window.setTimeout(load, 3000);
        }
      }
    }
    void load();
    return () => {active = false; window.clearTimeout(timer);};
  }, [id]);

  return <>
    <a className="back" href="/operations" onClick={e => {e.preventDefault(); navigate("/operations");}}><ArrowLeft size={17}/> Все операции</a>
    <div className="page-heading"><div><h1>Отчёт проверки</h1><p>{run ? catalog?.systems.find(s => s.system_key === run.system_key)?.title ?? title(run) : "Загрузка операции…"}</p></div>{run && <Status status={run.status}/>}</div>
    {error && <div className="message error" role="alert"><CircleAlert size={18}/>{error}</div>}
    {run && <>
      <section className="panel run-meta">
        <div><span>ID операции</span><strong className="mono">{run.run_id}</strong>
          <button type="button" className="icon-button" aria-label="Копировать ID" onClick={() => {
            if (navigator.clipboard) void navigator.clipboard.writeText(run.run_id).then(() => setCopied(true)).catch(() => setCopied(false));
          }}><Copy size={15}/></button>{copied && <span role="status">Скопировано</span>}</div>
        <div><span>Создана</span><strong>{formatTime(run.created_at)}</strong></div>
        <div><span>Длительность</span><strong>{elapsed(run.duration_ms)}</strong></div>
        <div><span>Версия правил</span><strong>{run.rules_version}</strong></div>
      </section>

      <Flow run={run} filter={code=>{choose({code});document.getElementById("issues")?.scrollIntoView()}}/>
      {run.failure && <div className="message error" role="alert"><CircleAlert size={18}/>{run.failure}</div>}
      <div className="metrics report-metrics">
        {([["Проверено строк", run.summary.rows], ["Ошибки", run.summary.errors], ["Предупреждения", run.summary.warnings]] as const).map(([label, amount]) =>
          <div className="panel metric" key={label}><div><span>{label}</span><strong>{num(amount)}</strong></div></div>)}
        <div className="panel metric"><div><span>Итог качества</span><div className="quality">{quality(run)}</div></div></div>
      </div>

      <section className="panel">
        <div className="section-head"><div><h2>Ход проверки</h2><p>Время шагов по Москве</p></div></div>
        <div className="table-scroll"><table>
          <thead><tr><th>Шаг</th><th>Статус</th><th>Начало</th><th>Окончание</th><th>Длительность</th></tr></thead>
          <tbody>{run.steps.map(step => <tr key={step.ordinal}><td className="step-name">
            <strong>{step.name}</strong><StepNote step={step} catalog={catalog}/>
          </td><td><Status status={step.status}/></td><td className="nowrap">{formatTime(step.started_at)}</td><td className="nowrap">{formatTime(step.ended_at)}</td><td>{elapsed(step.duration_ms)}</td></tr>)}</tbody>
        </table></div>
      </section>

      <section className="panel">
        <div className="section-head"><div><h2>Файлы операции</h2><p>Состав закреплён при запуске</p></div><span className="badge neutral">{num(run.files.length)} файлов</span></div>
        {run.files.length ? <div className="table-scroll"><table>
          <thead><tr><th>Файл и ID загрузки</th><th>Время импорта</th><th>Профиль</th><th className="right">Строки</th></tr></thead>
          <tbody>{run.files.map(file => <tr key={file.upload_id}><td><div className="file-title"><FileSpreadsheet size={16}/>
            <span>{file.filename}<small className="mono">{file.upload_id}</small></span></div></td>
            <td className="nowrap">{formatTime(file.imported_at)}</td><td>{file.profile_version}</td><td className="right">{num(file.row_count)}</td></tr>)}</tbody>
        </table></div> : <div className="blank">Для проверки не выбраны загрузки.</div>}
      </section>

      <IssueTable key={run.run_id} chosen={chosen} run={run} catalog={catalog}/>
    </>}
  </>;
}

function StepNote({step, catalog}: {step: Step; catalog: Catalog | null}) {
  const names = (keys: string[]) => keys.map(key => catalog?.items.find(d => d.dataset_key === key)?.title ?? key).join(", ");
  if (step.details.reason) return <small>{step.details.reason}</small>;
  if (step.details.missing?.length) return <small>Отсутствуют {names(step.details.missing)}</small>;
  if (Array.isArray(step.details.files)) return <small>{num(step.details.rows)} строк в {step.details.files.length} файлах</small>;
  if (step.details.candidates?.length) return <small>Проверено кандидатов на связь {step.details.candidates.length}</small>;
  return null;
}

function IssueTable({run, catalog,chosen}: {chosen:{code:string}; run: RunDetail; catalog: Catalog | null}) {
  const [items, setItems] = useState<Issue[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [level, setLevel] = useState("");
  const [file, setFile] = useState("");
  const [column, setColumn] = useState("");
  const [rule, setRule] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(()=>{setRule(chosen.code);setLevel("");setFile("");setColumn("");setPage(1)},[chosen]);
  const pageSize = 20;
  const signature = run.steps.map(step => step.status).join(",");
  useEffect(() => {
    let active = true;
    const params = new URLSearchParams({page: String(page), page_size: String(pageSize)});
    if (level) params.set("level", level);
    if (file) params.set("upload_id", file);
    if (column.trim()) params.set("column", column.trim());
    if (rule.trim()) params.set("rule_id", rule.trim());
    setLoading(true);
    const timer = window.setTimeout(() => {
      api<{items: Issue[]; total: number}>("/checks/" + run.run_id + "/issues?" + params)
        .then(result => {if (active) {setItems(result.items); setTotal(result.total); setError("");}})
        .catch((e: Error) => {if (active) setError(e.message);})
        .finally(() => {if (active) setLoading(false);});
    }, 180);
    return () => {active = false; window.clearTimeout(timer);};
  }, [run.run_id, signature, page, level, file, column, rule]);

  return <><section id="issues" className="panel">
    <div className="section-head"><div><h2>Замечания</h2><p>Исходные значения и правила проверки</p></div><ListFilter size={20} className="subtle"/></div>
    <div className="filters">
      <div className="field"><label htmlFor="issue-file">Файл</label><select id="issue-file" value={file} onChange={e => {setFile(e.target.value); setPage(1);}}>
        <option value="">Все файлы</option>{run.files.map(f => <option value={f.upload_id} key={f.upload_id}>{f.filename}</option>)}
      </select></div>
      <label className="field">Колонка<input placeholder="Например, dirty_price" value={column} onChange={e => {setColumn(e.target.value); setPage(1);}}/></label>
      <div className="field"><label htmlFor="issue-level">Уровень</label><select id="issue-level" value={level} onChange={e => {setLevel(e.target.value); setPage(1);}}>
        <option value="">Все уровни</option><option value="error">Ошибки</option><option value="warning">Предупреждения</option>
      </select></div>
      <label className="field">Код правила<input placeholder="Например, REPO_DIRECTION" value={rule} onChange={e => {setRule(e.target.value); setPage(1);}}/></label>
    </div>
    {error && <div className="message error" role="alert"><CircleAlert size={18}/>{error}</div>}
    <div className="table-scroll"><table className="issues-table">
      <thead><tr><th>Источник и строка</th><th>Колонка / значение</th><th>Правило и причина</th><th>Уровень</th></tr></thead>
      <tbody>{items.map(issue => <tr key={issue.id}><td>
        <strong>{issue.filename ?? catalog?.items.find(d => d.dataset_key === issue.dataset_key)?.title ?? issue.dataset_key}</strong>
        {issue.upload_id && <small className="mono">{issue.upload_id}</small>}
        {issue.sheet && <small>Лист {issue.sheet}</small>}
        {issue.row_number !== null && <small>Строка {issue.row_number}</small>}
      </td><td>{issue.fields.length ? issue.fields.map(field => <div className="issue-field" key={field.name}>
        <code>{field.name}</code>{field.address && <span className="cell-address">{field.address}</span>}
        <code className="raw">{field.value === null ? "∅" : JSON.stringify(field.value)}</code>
      </div>) : "—"}</td><td><code>{issue.rule_id}</code><p>{issue.reason}</p><Trace issue={issue} run={run}/></td>
      <td><span className={"badge " + (issue.level === "error" ? "bad" : "warn")}>{issue.level === "error" ? "Ошибка" : "Предупреждение"}</span></td></tr>)}</tbody>
    </table></div>
    {!items.length && <div className="blank">{loading ? "Загрузка замечаний…" : "Нет замечаний по выбранным фильтрам."}</div>}
    {total > 0 && <Pager total={total} page={page} size={pageSize} change={setPage}/>}
  </section></>;
}

function Pager({total, page, size, change}: {total: number; page: number; size: number; change: (page: number) => void}) {
  return <div className="table-footer pager">
    <span>{num((page - 1) * size + 1)}–{num(Math.min(page * size, total))} из {num(total)}</span>
    <div><button className="icon-button" aria-label="Предыдущая страница" disabled={page === 1} onClick={() => change(page - 1)}><ChevronLeft size={19}/></button>
      <button className="icon-button" aria-label="Следующая страница" disabled={page * size >= total} onClick={() => change(page + 1)}><ChevronRight size={19}/></button></div>
  </div>;
}
