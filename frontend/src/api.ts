export type SystemKey = "limits" | "prudential_risk";
export type System = {system_key: SystemKey; title: string; dataset_keys: string[]};
export type Dataset = {
  dataset_key: string; title: string; systems: SystemKey[]; format: string;
  rules:{rule_id:string,reason:string,level:string,condition:string,fields:string[]}[];
  example: string; filename_pattern: string; aliases: string[]; available: boolean;
  headers: string[]; upload_count: number; latest_upload_id: string | null;
};
export type Catalog = {items: Dataset[]; systems: System[]; rules_version: string};
export type Upload = {
  upload_id: string; dataset_key: string; filename: string; imported_at: string;
  row_count: number; byte_size: number; profile_version: string; sha256: string;
  systems: SystemKey[]; status: string; duplicate?: boolean; headers?: string[];
  diagnostics?: {extra_columns: string[]; sheet?: string};
};
export type Step = {
  ordinal: number; name: string; status: string; started_at: string | null;
  ended_at: string | null; duration_ms: number | null;
  details: {
    reason?: string; rows?: number; files?: number | {upload_id: string; filename: string; rows: number}[];
    missing?: string[]; unavailable?: string[]; candidates?: {rule_id: string; reason: string}[];
  };
};
export type Run = {
  run_id: string; scope: "system" | "file"; system_key: SystemKey | null;
  status: string; created_at: string; started_at: string | null; ended_at: string | null;
  duration_ms: number | null; rules_version: string; files: Upload[];
  summary: {rows?: number; files?: number; errors?: number; warnings?: number; quality?: string};
  failure?: string | null;
};
export type RunDetail = Run & {events:{id:number,at:string,actor:string,action:string,ordinal:number,note:string,run_id:string}[],groups:{rule_id:string,n:number,level:string}[],steps: Step[]};
export type Issue = {
  record_number:number|null; id: number; filename: string | null; upload_id: string | null; dataset_key: string;
  row_number: number | null; sheet: string | null; level: "error" | "warning";
  rule_id: string; reason: string; fields: {name: string; value: unknown; address: string | null}[];
};

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api" + path, init);
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const detail = payload?.detail;
    const message = detail?.message || (response.status === 403 ? "Режим просмотра. Изменения доступны оператору" : response.status === 413 ? "Файл превышает лимит загрузки" : "Ошибка запроса (" + response.status + ")");
    const missing = detail?.missing_columns?.join(", ");
    const duplicate = detail?.duplicates?.join(", ");
    const place = [detail?.sheet && "лист «" + detail.sheet + "»", detail?.row_number && "строка " + detail.row_number].filter(Boolean).join(", ");
    throw new Error([message, place, missing, duplicate].filter(Boolean).join(" · "));
  }
  return response.json();
}

export function startCheck(payload: object) {
  return api<{run_id: string}>("/checks", {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  });
}

export const systemShort: Record<SystemKey, string> = {limits: "Лимиты", prudential_risk: "Пруденциальный риск"};
export const num = (value: number | undefined) => value === undefined ? "—" : value.toLocaleString("ru-RU");
const formatter = new Intl.DateTimeFormat("ru-RU", {
  day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit",
  timeZone: "Europe/Moscow",
});
export const formatTime = (value: string | null) => value ? formatter.format(new Date(value)) : "—";
export function elapsed(ms: number | null) {
  if (ms === null) return "—";
  if (ms < 1000) return num(ms) + " мс";
  return (ms / 1000).toLocaleString("ru-RU", {maximumFractionDigits: 2}) + " с";
}
