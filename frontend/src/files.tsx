import {useEffect, useRef, useState} from "react";
import {ArrowRight, CheckCircle2, ChevronRight, CircleAlert, CloudUpload, Database, FileSpreadsheet, Files, Play, ShieldCheck, X} from "lucide-react";
import {api, formatTime, num, startCheck, systemShort, type Catalog, type Dataset, type SystemKey, type Upload} from "./api";

type Props = {catalog: Catalog; refresh: () => Promise<void>; navigate: (url: string) => void};

export function FilesPage({catalog, refresh, navigate}: Props) {
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [loading, setLoading] = useState(true);
  const [selection, setSelection] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [tab, setTab] = useState<"all" | SystemKey>("all");
  const [filter, setFilter] = useState("");
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [drag, setDrag] = useState(false);
  const [modal, setModal] = useState(false);
  const [expanded, setExpanded] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);

  const reload = () => api<{items: Upload[]}>("/uploads").then(result => setUploads(result.items));
  useEffect(() => {reload().catch((e: Error) => setError(e.message)).finally(() => setLoading(false));}, []);

  function choose(candidate: File | null) {
    setFile(candidate);
    setNotice("");
    setError("");
    if (candidate) {
      const match = catalog.items.find(d => d.available && new RegExp("^" + d.filename_pattern + "$", "iu").test(candidate.name));
      if (match) setSelection(match.dataset_key);
    }
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!file || !selection) return;
    setError("");
    setNotice("");
    setPending("upload");
    try {
      const data = new FormData();
      data.set("file", file);
      data.set("dataset_key", selection);
      const upload = await api<Upload>("/uploads", {method: "POST", body: data});
      setNotice(upload.duplicate
        ? "Этот файл уже загружен. Сохранена прежняя версия."
        : "Импорт завершён. Сохранено строк: " + num(upload.row_count) + ".");
      chooseInputReset();
      await Promise.all([reload(), refresh()]);
    } catch (e) {
      setError((e as Error).message);
    } finally {setPending("");}
  }

  function chooseInputReset() {
    setFile(null);
    if (fileInput.current) fileInput.current.value = "";
  }

  async function launch(payload: object, key: string) {
    setError("");
    setPending(key);
    try {
      const run = await startCheck(payload);
      navigate("/operations/" + run.run_id);
    } catch (e) {
      setError((e as Error).message);
      throw e;
    } finally {setPending("");}
  }

  const configured = catalog.items.filter(d => d.available);
  const source = configured.find(d => d.dataset_key === selection);
  const visible = uploads.filter(u => (tab === "all" || u.systems.includes(tab)) && (!filter || u.dataset_key === filter));
  const sourcesForTab = catalog.items.filter(d => tab === "all" || d.systems.includes(tab));
  const loadedSources = new Set(uploads.map(u => u.dataset_key)).size;
  const totalRows = uploads.reduce((sum, u) => sum + u.row_count, 0);

  return <>
    <div className="page-heading">
      <div><h1>Файлы</h1><p>Загружайте исходные данные и проверяйте их готовность по двум системам.</p></div>
      <button className="button secondary check-button" disabled={!!pending} onClick={() => setModal(true)}><ShieldCheck size={18}/> Проверить систему</button>
    </div>

    <div className="metrics">
      <Metric icon={<Database size={19}/>} label="Источники с данными" value={num(loadedSources) + " / " + num(configured.length)}/>
      <Metric icon={<Files size={19}/>} label="Загружено файлов" value={num(uploads.length)}/>
      <Metric icon={<FileSpreadsheet size={19}/>} label="Сохранено строк" value={num(totalRows)}/>
    </div>

    <section className="panel upload-panel">
      <div className="section-title"><span className="section-icon"><CloudUpload size={23}/></span>
        <div><h2>Загрузка файла</h2><p>Поддерживаются CSV и XLSX до 25 МиБ.</p></div>
      </div>
      <form className="upload-form" onSubmit={submit}>
        <div className="field"><label htmlFor="source-type">Источник</label>
          <select id="source-type" value={selection} aria-describedby={source ? "source-pattern" : undefined}
            onChange={event => {setSelection(event.target.value); setError("");}}>
            <option value="">Выберите тип источника</option>
            {configured.map(d => <option key={d.dataset_key} value={d.dataset_key}>{d.title} — {d.dataset_key}</option>)}
          </select>
          {source && <small className="hint" id="source-pattern">{source.example}</small>}
        </div>
        <div className="field">Файл
          <input ref={fileInput} type="file" id="input-file" aria-label="Файл" accept=".csv,.xlsx" onChange={e => choose(e.target.files?.[0] ?? null)}/>
          <label className={"drop-zone" + (drag ? " dragging" : "")} htmlFor="input-file"
            onDragOver={e => {e.preventDefault(); setDrag(true);}} onDragLeave={() => setDrag(false)}
            onDrop={e => {e.preventDefault(); setDrag(false); choose(e.dataTransfer.files[0] ?? null);}}>
            <FileSpreadsheet size={18}/><span>{file?.name ?? "Выберите или перетащите файл"}</span>
          </label>
        </div>
        <button type="submit" className="button primary upload-button" disabled={!file || !selection || !!pending}>
          {pending === "upload" ? "Загрузка…" : "Загрузить"} <ArrowRight size={17}/>
        </button>
      </form>
      {notice && <div className="message success" role="status"><CheckCircle2 size={18}/>{notice}</div>}
      {error && !modal && <div className="message error" role="alert"><CircleAlert size={18}/>{error}</div>}
    </section>

    <section className="panel">
      <div className="section-head"><div><h2>Загруженные файлы</h2><p>Версии источников, доступные для проверок</p></div>
        <select aria-label="Фильтр по источнику" value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="">Все источники</option>{sourcesForTab.map(d => <option key={d.dataset_key} value={d.dataset_key}>{d.title}</option>)}
        </select>
      </div>
      <div className="tabs" aria-label="Фильтр по системе">
        {(["all", "limits", "prudential_risk"] as const).map(key =>
          <button key={key} className={tab === key ? "selected" : ""} aria-pressed={tab === key}
            onClick={() => {setTab(key); setFilter("");}}>{key === "all" ? "Все файлы" : systemShort[key]}</button>)}
      </div>
      <div className="table-scroll">
        <table>
          <thead><tr><th>Файл и источник</th><th>Система</th><th>Импорт</th><th className="right">Строки</th><th>Статус</th><th>Действие</th></tr></thead>
          <tbody>{visible.map(upload => {
            const dataset = catalog.items.find(d => d.dataset_key === upload.dataset_key);
            const open = expanded === upload.upload_id;
            return <UploadRows key={upload.upload_id} upload={upload} dataset={dataset} open={open}
              toggle={() => setExpanded(open ? "" : upload.upload_id)} disabled={!!pending}
              onCheck={() => {void launch({scope: "file", upload_id: upload.upload_id}, upload.upload_id).catch(() => undefined);}}/>;
          })}</tbody>
        </table>
      </div>
      {visible.length === 0 && <div className="blank"><Files size={24}/><strong>{loading ? "Загружаем список…" : "Файлов пока нет"}</strong>
        <span>{loading ? "" : uploads.length ? "Измените фильтр, чтобы увидеть другие загрузки." : "После импорта файл появится в этом списке."}</span></div>}
      {visible.length > 0 && <div className="table-footer">Показано файлов <strong>{num(visible.length)}</strong></div>}
    </section>

    {modal && <SystemDialog catalog={catalog} uploads={uploads} initial={tab === "all" ? "limits" : tab}
      onClose={() => setModal(false)} pending={pending === "system"}
      onStart={(system, ids, simulate) => launch({simulate,scope: "system", system_key: system, upload_ids: ids}, "system")}/>}
  </>;
}

function Metric({icon, label, value}: {icon: React.ReactNode; label: string; value: string}) {
  return <div className="panel metric"><div><span>{label}</span><strong>{value}</strong></div><div className="metric-icon">{icon}</div></div>;
}

function UploadRows({upload, dataset, open, toggle, onCheck, disabled}: {
  upload: Upload; dataset?: Dataset; open: boolean; toggle: () => void; onCheck: () => void; disabled: boolean;
}) {
  return <><tr>
    <td><button className="file-title" onClick={toggle} aria-expanded={open}>
      <FileSpreadsheet size={17}/><span>{upload.filename}<small>{dataset?.title ?? upload.dataset_key}</small></span><ChevronRight size={14} className={open ? "turned" : ""}/>
    </button></td>
    <td className="subtle">{upload.systems.length > 1 ? "Обе системы" : systemShort[upload.systems[0]]}</td>
    <td className="nowrap">{formatTime(upload.imported_at)}</td><td className="right">{num(upload.row_count)}</td>
    <td><span className="badge good"><CheckCircle2 size={13}/> Импортирован</span></td>
    <td><button className="text-button nowrap" onClick={onCheck} disabled={disabled}><Play size={14}/> Проверить файл</button></td>
  </tr>{open && <tr><td colSpan={6}><div className="upload-detail">
    <span>ID загрузки <code>{upload.upload_id}</code></span><span>Версия профиля <strong>{upload.profile_version}</strong></span>
    <span>Размер <strong>{num(upload.byte_size)} байт</strong></span>
    <span>SHA-256 <code>{upload.sha256}</code></span>
    {upload.diagnostics?.sheet && <span>Лист <strong>{upload.diagnostics.sheet}</strong></span>}
    {!!upload.diagnostics?.extra_columns.length && <span>Дополнительные колонки <code>{upload.diagnostics.extra_columns.join(", ")}</code></span>}
  </div></td></tr>}</>;
}

function SystemDialog({catalog, uploads, initial, onClose, pending, onStart}: {
  catalog: Catalog; uploads: Upload[]; initial: SystemKey; onClose: () => void; pending: boolean;
  onStart: (system: SystemKey, ids: string[], simulate:boolean) => Promise<void>;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [system, setSystem] = useState(initial);
  const [simulate,demo]=useState(false);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  useEffect(() => {dialog.current?.showModal();}, []);
  const datasets = catalog.items.filter(d => d.systems.includes(system));
  const selected = (d: Dataset) => overrides[d.dataset_key] ?? d.latest_upload_id ?? "";
  const chosen = datasets.map(selected).filter(Boolean);
  return <dialog ref={dialog} aria-labelledby="check-system-title" onCancel={e => {e.preventDefault(); if (!pending) onClose();}}>
    <div className="dialog-head"><div><h2 id="check-system-title">Проверка системы</h2><p>Выберите версии файлов для этой операции.</p></div>
      <button className="icon-button" disabled={pending} onClick={onClose} aria-label="Закрыть"><X size={21}/></button></div>
    <div className="dialog-body">
      <div className="field"><label htmlFor="check-system-select">Система</label>
        <select id="check-system-select" value={system} onChange={e => {setSystem(e.target.value as SystemKey); setOverrides({}); setError("");}}>
          {catalog.systems.map(s => <option key={s.system_key} value={s.system_key}>{s.title}</option>)}
        </select>
      </div>
      <div className="version-list">{datasets.map(d => {
        const versions = uploads.filter(u => u.dataset_key === d.dataset_key);
        return <label key={d.dataset_key} className="version"><span><strong>{d.title}</strong><small>{d.dataset_key}</small></span>
          {versions.length ? <select aria-label={d.title} value={selected(d)}
            onChange={e => setOverrides({...overrides, [d.dataset_key]: e.target.value})}>
            <option value="">Пропустить источник</option>
            {versions.map(u => <option key={u.upload_id} value={u.upload_id}>{u.filename} · {formatTime(u.imported_at)} · {u.upload_id.slice(0, 8)}</option>)}
          </select> : <span className="badge warn">{d.available ? "Файл отсутствует" : "Источник вне комплекта"}</span>}
        </label>;
      })}</div>
      {error && <div className="message error" role="alert"><CircleAlert size={18}/>{error}</div>}
    </div>
    <label style={{padding:14}}><input type="checkbox" checked={simulate} onChange={e=>demo(e.target.checked)}/> Демо-сбой сервиса до ручного повтора шага</label>
    <div className="dialog-footer"><span>Выбрано файлов <strong>{chosen.length}</strong></span>
      <button className="button primary" disabled={pending} onClick={() => {
        setError(""); void onStart(system, chosen, simulate).catch((e: Error) => setError(e.message));
      }}><Play size={17}/>{pending ? "Создаём операцию…" : "Запустить проверку"}</button></div>
  </dialog>;
}
