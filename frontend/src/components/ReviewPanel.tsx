"use client";

import { ClauseRecord } from "@/types";
import { useState } from "react";
import styles from "./ReviewPanel.module.css";

interface Props {
  draftText: string;
  originalClauses: ClauseRecord[];
  placeholdersMissing: string[];
  validationReport?: Record<string, unknown>;
  assemblyReport?: Record<string, unknown>;
  retrievalReport?: Record<string, unknown>;
  draftingPlan?: Record<string, unknown>;
  onApprove: (editedText: string, notes: string) => void;
  onReject: (notes: string) => void;
  loading?: boolean;
}

type RequirementEvidence = {
  requirement?: string;
  resolution_type?: "template" | "policy" | "unresolved";
  source_document?: string;
  source_clause?: string;
  similarity_score?: number;
  contract_section?: string;
  action?: string;
  message?: string;
};

export function ReviewPanel({
  draftText,
  originalClauses,
  placeholdersMissing,
  validationReport,
  assemblyReport,
  retrievalReport,
  draftingPlan,
  onApprove,
  onReject,
  loading,
}: Props) {
  const [editedText, setEditedText] = useState(draftText);
  const [notes, setNotes] = useState("");
  const retrievalCount =
    typeof retrievalReport?.retrieved_count === "number" ? retrievalReport.retrieved_count : 0;
  const retrievalSource =
    typeof retrievalReport?.pool_source === "string" ? retrievalReport.pool_source : "";
  const selectedClauseCount = Array.isArray(draftingPlan?.selected_clause_ids)
    ? draftingPlan.selected_clause_ids.length
    : 0;
  const draftingReasoning =
    typeof draftingPlan?.reasoning === "string" ? draftingPlan.reasoning : "";
  const grounding = assemblyReport?.grounding as { grounding_passed?: boolean } | undefined;
  const groundingPassed = grounding?.grounding_passed !== false;
  const requirementResolution = assemblyReport?.requirement_resolution as
    | { requirements?: RequirementEvidence[]; human_review_entries?: RequirementEvidence[] }
    | undefined;
  const requirementEvidence = Array.isArray(requirementResolution?.requirements)
    ? requirementResolution.requirements
    : [];
  const humanReviewEntries = Array.isArray(requirementResolution?.human_review_entries)
    ? requirementResolution.human_review_entries
    : [];

  const originalText = originalClauses
    .sort((a, b) => a.order_index - b.order_index)
    .map((c) => {
      const header = c.section_title ? `\n${c.section_title}\n` : "";
      return `${header}${c.content}`;
    })
    .join("\n\n");

  return (
    <div className={styles.container}>
      <div className={styles.alerts}>
        {placeholdersMissing.length > 0 && (
          <div className={styles.alertWarning}>
            Unfilled placeholders: {placeholdersMissing.join(", ")}
          </div>
        )}
        {validationReport && !validationReport.passed && (
          <div className={styles.alertWarning}>
            {(validationReport.summary as string) || "Validation issues found"}
          </div>
        )}
        {retrievalReport && (
          <div className={styles.alertInfo}>
            Retriever matched {retrievalCount} approved clauses
            {retrievalSource && ` (${retrievalSource})`}
          </div>
        )}
        {draftingPlan && (
          <div className={styles.alertInfo}>
            Drafter selected {selectedClauseCount} clauses
            {draftingReasoning && ` - ${draftingReasoning}`}
          </div>
        )}
        {!groundingPassed && (
          <div className={styles.alertWarning}>
            Grounding check: some segments may need review
          </div>
        )}
        {humanReviewEntries.map((entry, index) => (
          <div key={`${entry.requirement || "review"}-${index}`} className={styles.alertWarning}>
            {(entry.message as string) || "No approved policy found. Human review required."}
            {entry.requirement && ` Requirement: ${entry.requirement}`}
          </div>
        ))}
      </div>

      {requirementEvidence.length > 0 && (
        <div className={styles.resolutionPanel}>
          <h3>Requirement Resolution</h3>
          <div className={styles.resolutionList}>
            {requirementEvidence.map((entry, index) => (
              <div key={`${entry.requirement || "requirement"}-${index}`} className={styles.resolutionItem}>
                <div className={styles.resolutionHeader}>
                  <span>{entry.resolution_type || "unresolved"}</span>
                  <span>{entry.action || "review"}</span>
                  {typeof entry.similarity_score === "number" && (
                    <span>{entry.similarity_score.toFixed(2)}</span>
                  )}
                </div>
                <p>{entry.requirement}</p>
                {entry.source_clause && <small>{entry.source_clause}</small>}
                {entry.contract_section && <small>Location: {entry.contract_section}</small>}
              </div>
            ))}
          </div>
        </div>
      )}

      <div className={styles.split}>
        <div className={styles.panel}>
          <h3>Approved Source Clauses</h3>
          <pre className={styles.textPane}>{originalText}</pre>
        </div>
        <div className={styles.panel}>
          <h3>AI Draft (editable)</h3>
          <textarea
            className={styles.editor}
            value={editedText}
            onChange={(e) => setEditedText(e.target.value)}
            rows={24}
          />
        </div>
      </div>

      <div className={styles.notes}>
        <label>Reviewer Notes</label>
        <textarea
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="Optional review comments..."
          rows={2}
        />
      </div>

      <div className={styles.actions}>
        <button
          className="btn-danger"
          disabled={loading}
          onClick={() => onReject(notes)}
        >
          Reject
        </button>
        <button
          className="btn-success"
          disabled={loading}
          onClick={() => onApprove(editedText, notes)}
        >
          Approve
        </button>
      </div>
    </div>
  );
}
