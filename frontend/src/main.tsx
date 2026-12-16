import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";
import {Activity, ArrowUpRight, Database, Files, Layers3, Workflow} from "lucide-react";
import {api, type Catalog} from "./api";
import {FilesPage} from "./files";
import {History, Report} from "./operations";
import "./style.css";
import {Dashboard,Dictionary,Profiles} from "./overview";

function App() {
  const [route, setRoute] = useState(window.location.pathname);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [initialError, setInitialError] = useState("");
  useEffect(() => {
    const pop = () => setRoute(window.location.pathname);
    window.addEventListener("popstate", pop);
    return () => window.removeEventListener("popstate", pop);
  }, []);
  const navigate = (to: string) => {
    window.history.pushState({}, "", to);
    setRoute(to);
    window.scrollTo(0, 0);
  };
  const refresh = () => api<Catalog>("/datasets").then(setCatalog);
  useEffect(() => {refresh().catch((e: Error) => setInitialError(e.message));}, []);
  const runId = route.match(/^\/operations\/([^/]+)$/)?.[1];
  const operations = route.startsWith("/operations");
  const noCatalog = !catalog && (
    <div className="panel blank">
      {initialError || "Загружаем каталог источников…"}
      {initialError && <button className="button secondary" onClick={() => {
        setInitialError(""); refresh().catch((e: Error) => setInitialError(e.message));
      }}>Повторить</button>}
    </div>
  );
  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-icon"><Workflow size={25}/></div>
        <div><strong>Оркестратор</strong><span>рыночного риска</span></div>
      </div>
      <nav aria-label="Основная навигация">
        {Object.entries({"/":"Обзор","/profiles":"Профили и версии","/rules":"Правила"}).map(([url,name])=><a key={url} className={route===url?"active":""} href={url} onClick={e=>{e.preventDefault();navigate(url)}}><Layers3 size={19}/>{name}</a>)}
        <a href="/files" className={route==="/files"?"active":""} onClick={e => {e.preventDefault(); navigate("/files");}}><Files size={19}/> Файлы</a>
        <a href="/operations" className={operations ? "active" : ""} aria-current={operations ? "page" : undefined} onClick={e => {e.preventDefault(); navigate("/operations");}}><Activity size={19}/> Операции</a>
      </nav>
      <div className="sidebar-bottom"><Layers3 size={18}/><span>Рыночный риск<span>Контроль качества данных</span></span></div>
    </aside>
    <div className="main-shell">
      <header className="topbar"><span><Database size={16}/> Данные рыночного риска</span><a href="/api/docs" target="_blank" rel="noreferrer">Документация API <ArrowUpRight size={15}/></a></header>
      <main>
        {route==="/"? <Dashboard/> : route==="/profiles"? <Profiles/> : route==="/rules"&&catalog?<Dictionary catalog={catalog}/> : runId ? <Report key={runId} id={runId} catalog={catalog} navigate={navigate}/> :
          operations ? <History navigate={navigate}/> :
          catalog ? <FilesPage catalog={catalog} refresh={refresh} navigate={navigate}/> : noCatalog}
      </main>
    </div>
  </div>;
}

createRoot(document.getElementById("root")!).render(<App/>);
