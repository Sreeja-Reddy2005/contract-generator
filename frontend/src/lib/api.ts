const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function request<T>(
  path: string,
  token: string | null,
  options: RequestInit = {},
): Promise<T> {
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string>),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  if (!(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const detail = err.detail;
    const message =
      typeof detail === "string"
        ? detail
        : detail?.message
          ? `${detail.message}${detail.missing_placeholders?.length ? `: ${detail.missing_placeholders.join(", ")}` : ""}`
          : "Request failed";
    throw new ApiError(message, res.status);
  }
  return res.json();
}

export const api = {
  health: (token: string | null) =>
    request<{ status: string; vector_store_ready: boolean }>("/health", token),

  listDocumentTypes: (token: string | null) =>
    request<{ document_types: import("@/types").DocumentTypeMetadata[]; total: number }>(
      "/documents/types",
      token,
    ),

  getSchema: (token: string | null, documentTypeId: string) =>
    request<import("@/types").DynamicSchemaResponse>(
      `/documents/types/${documentTypeId}/schema`,
      token,
    ),

  ingest: (token: string | null, formData: FormData) =>
    request<{
      document_type_id: string;
      clauses_extracted: number;
      placeholders_detected: string[];
      message: string;
    }>("/ingest", token, { method: "POST", body: formData }),

  getCatalog: (token: string | null) =>
    request<{
      categories: { id: string; label: string }[];
      intents: { id: string; label: string }[];
      party_roles: string[];
      requirement_topics: { id: string; label: string }[];
    }>("/catalog", token),

  getTemplates: (token: string | null) =>
    request<{ templates: { id: string; label: string }[] }>("/catalog/templates", token),

  matchTemplate: (
    token: string | null,
    body: { category?: string; intent?: string; contract_name?: string },
  ) =>
    request<{
      best_match: { document_type_id: string; display_name: string; match_score: number } | null;
      alternatives: { document_type_id: string; display_name: string }[];
    }>("/catalog/match-template", token, { method: "POST", body: JSON.stringify(body) }),

  getPartyRoles: (token: string | null, category?: string) =>
    request<{ party_a_roles: string[]; party_b_roles: string[] }>(
      `/catalog/party-roles${category ? `?category=${encodeURIComponent(category)}` : ""}`,
      token,
    ),

  generate: (
    token: string | null,
    body: {
      document_type_id?: string;
      basic_details?: unknown;
      form_data: Record<string, unknown>;
      requirements_text?: string;
    },
  ) =>
    request<import("@/types").GenerateContractResponse>("/contracts/generate", token, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getJob: (token: string | null, jobId: string) =>
    request<import("@/types").JobStatusResponse>(`/contracts/jobs/${jobId}`, token),

  review: (
    token: string | null,
    body: { job_id: string; approved: boolean; edited_text?: string; reviewer_notes?: string },
  ) =>
    request<{
      job_id: string;
      status: string;
      message: string;
      downloads: { format: string; download_url: string; filename: string }[];
      validation_report?: Record<string, unknown>;
    }>("/contracts/review", token, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  export: (token: string | null, body: { job_id: string; format: string }) =>
    request<{ download_url: string; filename: string }>("/contracts/export", token, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  downloadUrl: (jobId: string, format?: string) =>
    `${API_BASE}/contracts/download/${jobId}${format ? `?format=${encodeURIComponent(format)}` : ""}`,
};
