"use client";

import { useCallback, useEffect, useState } from "react";
import { BasicDetailsForm, BasicDetails } from "@/components/BasicDetailsForm";
import { MatchDetailsForm, MatchDetails } from "@/components/MatchDetailsForm";
import { DynamicForm } from "@/components/DynamicForm";
import { ReviewPanel } from "@/components/ReviewPanel";
import { WorkflowSteps } from "@/components/WorkflowSteps";
import { useAuthToken } from "@/hooks/useAuthToken";
import { api } from "@/lib/api";
import {
  GenerateContractResponse,
  PlaceholderField,
} from "@/types";
import styles from "./page.module.css";

type Step = 0 | 1 | 2 | 3 | 4 | 5;

const emptyBasic: BasicDetails = {
  contract_name: "",
  category: "",
  approval_workflow: "",
  timezone: "org",
  jurisdiction: "",
};

const emptyMatchDetails: MatchDetails = {
  intent: "",
  party_a_role: "",
  party_b_role: "",
};

export default function HomePage() {
  const { token, refreshToken, isAuthenticated, loginWithRedirect } = useAuthToken();
  const [step, setStep] = useState<Step>(0);
  const [basicDetails, setBasicDetails] = useState<BasicDetails>(emptyBasic);
  const [matchDetails, setMatchDetails] = useState<MatchDetails>(emptyMatchDetails);
  const defaultCategories = [
    { id: "employment", label: "Employee Agreement" },
    { id: "mutual_nda", label: "Mutual NDA" },
    { id: "nda", label: "NDA / Confidentiality" },
    { id: "rental_agreement", label: "Rental Agreement" },
  ];

  const [catalog, setCatalog] = useState<{
    categories: { id: string; label: string }[];
    intents: { id: string; label: string }[];
    party_roles: string[];
  }>({ categories: defaultCategories, intents: [], party_roles: [] });
  const [contextualRoles, setContextualRoles] = useState<{
    party_a_roles: string[];
    party_b_roles: string[];
  }>({ party_a_roles: [], party_b_roles: [] });
  const [matchedTemplate, setMatchedTemplate] = useState<{
    document_type_id: string;
    display_name: string;
    match_score: number;
  } | null>(null);
  const [fields, setFields] = useState<PlaceholderField[]>([]);
  const [formValues, setFormValues] = useState<Record<string, string>>({});
  const [requirementsText, setRequirementsText] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<GenerateContractResponse | null>(null);
  const [exportFormat, setExportFormat] = useState("docx");
  const [approvedDownloads, setApprovedDownloads] = useState<
    { format: string; download_url: string; filename: string }[]
  >([]);
  const missingRequiredFields = fields.filter((field) => {
    if (!field.required) return false;
    const value = formValues[field.name] || field.default_value || "";
    return !String(value).trim();
  });

  useEffect(() => {
    if (!isAuthenticated) return;
    refreshToken().then(async (t) => {
      if (!t) return;
      try {
        const c = await api.getCatalog(t);
        setCatalog({
          categories: c.categories.length ? c.categories : defaultCategories,
          intents: c.intents,
          party_roles: c.party_roles,
        });
      } catch {
        /* catalog optional on first load */
      }
    });
  }, [isAuthenticated, refreshToken]);

  const handleBasicChange = (field: keyof BasicDetails, value: string) => {
    setBasicDetails((prev) => ({ ...prev, [field]: value }));
  };

  const handleMatchDetailsChange = (field: keyof MatchDetails, value: string) => {
    setMatchDetails((prev) => ({ ...prev, [field]: value }));
  };

  const handleContinueFromBasic = async () => {
    setError("");
    if (!basicDetails.category) {
      setError("Please select a category.");
      return;
    }
    setLoading(true);
    const t = await refreshToken();
    if (!t) return;
    try {
      const match = await api.matchTemplate(t, {
        category: basicDetails.category,
        contract_name: basicDetails.contract_name || undefined,
      });
      if (!match.best_match) {
        setError("No matching template found. Upload a template at /ingest first.");
        return;
      }
      setMatchedTemplate(match.best_match);
      
      // Load contextual party roles
      const rolesResp = await api.getPartyRoles(t, basicDetails.category);
      setContextualRoles(rolesResp);
      
      setMatchDetails(emptyMatchDetails);
      setStep(1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Template matching failed");
    } finally {
      setLoading(false);
    }
  };

  const handleContinueFromMatchDetails = async () => {
    setError("");
    if (!matchDetails.intent) {
      setError("Please select an intent.");
      return;
    }
    if (!matchDetails.party_a_role) {
      setError("Please select Party A role.");
      return;
    }
    if (!matchDetails.party_b_role) {
      setError("Please select Party B role.");
      return;
    }
    if (!matchedTemplate) return;

    setLoading(true);
    const t = await refreshToken();
    if (!t) return;
    try {
      const schema = await api.getSchema(t, matchedTemplate.document_type_id);
      setFields(schema.fields);
      setStep(2);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load form schema");
    } finally {
      setLoading(false);
    }
  };

  const handleGenerate = async () => {
    setError("");
    if (missingRequiredFields.length) {
      setError(
        `Please fill required fields: ${missingRequiredFields
          .map((field) => field.label || field.name)
          .join(", ")}`,
      );
      return;
    }
    setLoading(true);
    const t = await refreshToken();
    if (!t) {
      loginWithRedirect();
      return;
    }
    try {
      const res = await api.generate(t, {
        document_type_id: matchedTemplate?.document_type_id,
        basic_details: {
          ...basicDetails,
          intent: matchDetails.intent,
          party_a_role: matchDetails.party_a_role,
          party_b_role: matchDetails.party_b_role,
        },
        form_data: formValues,
        requirements_text: requirementsText.trim() || undefined,
      });
      setResult(res);
      setStep(4);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Generation failed");
    } finally {
      setLoading(false);
    }
  };

  const handleApprove = async (editedText: string, notes: string) => {
    if (!result) return;
    setLoading(true);
    const t = await refreshToken();
    if (!t) return;
    try {
      const review = await api.review(t, {
        job_id: result.job_id,
        approved: true,
        edited_text: editedText,
        reviewer_notes: notes,
      });
      setApprovedDownloads(review.downloads || []);
      for (const download of review.downloads || []) {
        const headers: Record<string, string> = { Authorization: `Bearer ${t}` };
        const blobRes = await fetch(`${process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1"}${download.download_url}`, { headers });
        if (!blobRes.ok) continue;
        const blob = await blobRes.blob();
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = download.filename;
        a.click();
        URL.revokeObjectURL(a.href);
      }
      setStep(5);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Review failed");
    } finally {
      setLoading(false);
    }
  };

  const handleReject = async (notes: string) => {
    if (!result) return;
    setLoading(true);
    const t = await refreshToken();
    if (!t) return;
    try {
      await api.review(t, { job_id: result.job_id, approved: false, reviewer_notes: notes });
      setError("Document rejected. Adjust details and regenerate.");
      setStep(0);
      setResult(null);
      setApprovedDownloads([]);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Reject failed");
    } finally {
      setLoading(false);
    }
  };

  const handleExport = async () => {
    if (!result) return;
    setLoading(true);
    const t = await refreshToken();
    if (!t) return;
    try {
      await api.export(t, { job_id: result.job_id, format: exportFormat });
      const url = api.downloadUrl(result.job_id, exportFormat);
      const headers: Record<string, string> = {};
      if (t) headers["Authorization"] = `Bearer ${t}`;
      const blobRes = await fetch(url, { headers });
      const blob = await blobRes.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `contract.${exportFormat}`;
      a.click();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Export failed");
    } finally {
      setLoading(false);
    }
  };

  if (!isAuthenticated) {
    return (
      <div className={styles.hero}>
        <h1>AI Corporate Contract Generator</h1>
        <p>
          Dynamic contract assembly from approved legal policies — select contract type,
          describe requirements in plain language, review, and export.
        </p>
        <button className="btn-primary" onClick={() => loginWithRedirect()}>Sign In to Continue</button>
      </div>
    );
  }

  return (
    <div>
      <h1 className={styles.title}>Generate Contract</h1>
      <p className={styles.subtitle}>
        Category → Template Match → Intent + Roles → Details → Requirements → Generate → Review → Export
      </p>

      <WorkflowSteps current={step} />
      {error && <div className={styles.error}>{error}</div>}

      {step === 0 && (
        <div className="card">
          <BasicDetailsForm
            value={basicDetails}
            categories={catalog.categories}
            onChange={handleBasicChange}
          />
          <div className={styles.actions}>
            <button className="btn-primary" disabled={loading} onClick={handleContinueFromBasic}>
              Continue → Match Template
            </button>
          </div>
        </div>
      )}

      {step === 1 && matchedTemplate && (
        <div className="card">
          <MatchDetailsForm
            value={matchDetails}
            matchedTemplateName={matchedTemplate.display_name}
            intents={catalog.intents}
            partyARoles={contextualRoles.party_a_roles}
            partyBRoles={contextualRoles.party_b_roles}
            onChange={handleMatchDetailsChange}
            token={token}
            onSelectTemplate={(id, label) => {
              setMatchedTemplate({ document_type_id: id, display_name: label, match_score: 1.0 });
            }}
          />
          <div className={styles.actions}>
            <button className="btn-secondary" onClick={() => setStep(0)}>Back</button>
            <button className="btn-primary" disabled={loading} onClick={handleContinueFromMatchDetails}>
              Continue → Fill Details
            </button>
          </div>
        </div>
      )}

      {step === 2 && matchedTemplate && (
        <div className="card">
          <div className={styles.matchBanner}>
            Template: <strong>{matchedTemplate.display_name}</strong>
            <span className={styles.matchScore}> (score {matchedTemplate.match_score})</span>
          </div>

          <DynamicForm
            fields={fields}
            values={formValues}
            onChange={(name, value) => setFormValues((prev) => ({ ...prev, [name]: value }))}
          />

          <div className={styles.nlSection}>
            <label htmlFor="requirements_text">Business Requirements (natural language)</label>
            <textarea
              id="requirements_text"
              className={styles.nlTextarea}
              rows={5}
              placeholder="Example: Electricity bill must be paid by the 5th of every month. Goods tax may increase by 5 percent annually. Tenant is responsible for pet damage and furniture maintenance."
              value={requirementsText}
              onChange={(e) => setRequirementsText(e.target.value)}
            />
            <span className={styles.nlHint}>
              Standard terms stay unchanged. The system retrieves matching approved optional clauses
              (utilities, pets, tax, deposits) from your policy library.
            </span>
          </div>

          <div className={styles.actions}>
            <button className="btn-secondary" onClick={() => setStep(1)}>Back</button>
            <button
              className="btn-primary"
              disabled={loading || missingRequiredFields.length > 0}
              onClick={() => {
                setStep(3);
                handleGenerate();
              }}
            >
              Generate Draft
            </button>
          </div>
        </div>
      )}

      {step === 3 && loading && (
        <div className="card">
          <p className={styles.loading}>
            Orchestrator → Requirement Collector → Retriever → Drafter → Validate → Review...
          </p>
        </div>
      )}

      {step >= 4 && result && (
        <ReviewPanel
          draftText={result.draft_text || ""}
          originalClauses={result.retrieved_clauses}
          placeholdersMissing={result.placeholders_missing}
          validationReport={result.validation_report}
          assemblyReport={result.assembly_report}
          retrievalReport={result.retrieval_report}
          draftingPlan={result.drafting_plan}
          onApprove={handleApprove}
          onReject={handleReject}
          loading={loading}
        />
      )}

      {step === 5 && result && (
        <div className={`card ${styles.exportCard}`}>
          <h2>Export Document</h2>
          <p>Approved. Final files were generated:</p>
          {approvedDownloads.length > 0 && (
            <ul>
              {approvedDownloads.map((download) => (
                <li key={`${download.format}-${download.filename}`}>{download.filename}</li>
              ))}
            </ul>
          )}
          <div className={styles.exportRow}>
            <select value={exportFormat} onChange={(e) => setExportFormat(e.target.value)}>
              <option value="docx">Word (.docx)</option>
              <option value="pdf">PDF (.pdf)</option>
            </select>
            <button className="btn-primary" disabled={loading} onClick={handleExport}>Download</button>
            <button className="btn-secondary" onClick={() => { setStep(0); setResult(null); }}>
              New Contract
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
