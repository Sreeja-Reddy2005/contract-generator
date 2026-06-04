export type WorkflowStatus =
  | "initialized"
  | "retrieved"
  | "drafted"
  | "validated"
  | "failed_validation"
  | "pending_review"
  | "approved"
  | "rejected"
  | "exported"
  | "failed";

export interface PlaceholderField {
  name: string;
  label?: string;
  field_type: string;
  required: boolean;
  default_value?: string;
  description?: string;
}

export interface DocumentTypeMetadata {
  document_type_id: string;
  display_name: string;
  description?: string;
  category?: string;
  placeholders: PlaceholderField[];
  clause_count: number;
  metadata?: Record<string, unknown>;
}

export interface ClauseRecord {
  clause_id: string;
  document_type_id: string;
  section_title?: string;
  content: string;
  placeholders: string[];
  order_index: number;
}

export interface GenerateContractResponse {
  job_id: string;
  status: WorkflowStatus;
  document_type_id: string;
  draft_text?: string;
  retrieved_clauses: ClauseRecord[];
  drafting_plan?: Record<string, unknown>;
  assembly_report?: Record<string, unknown>;
  retrieval_report?: Record<string, unknown>;
  validation_report?: Record<string, unknown>;
  placeholders_filled: Record<string, string>;
  placeholders_missing: string[];
  requires_review: boolean;
}

export interface JobStatusResponse {
  job_id: string;
  status: WorkflowStatus;
  document_type_id: string;
  form_data: Record<string, unknown>;
  draft_text?: string;
  original_clauses: ClauseRecord[];
  validation_report?: Record<string, unknown>;
  placeholders_filled: Record<string, unknown>;
  placeholders_missing: string[];
  reviewer_notes?: string;
  error?: string;
}

export interface DynamicSchemaResponse {
  document_type_id: string;
  display_name: string;
  fields: PlaceholderField[];
}
