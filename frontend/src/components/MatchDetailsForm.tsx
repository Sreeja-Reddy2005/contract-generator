"use client";

import { useEffect, useState } from "react";

export interface MatchDetails {
  intent: string;
  party_a_role: string;
  party_b_role: string;
}

interface CatalogOption {
  id: string;
  label: string;
}

interface Props {
  value: MatchDetails;
  matchedTemplateName: string;
  intents: CatalogOption[];
  partyARoles: string[];
  partyBRoles: string[];
  onChange: (field: keyof MatchDetails, value: string) => void;
  token: string | null;
  onSelectTemplate?: (id: string, label: string) => void;
}

export function MatchDetailsForm({
  value,
  matchedTemplateName,
  intents,
  partyARoles,
  partyBRoles,
  onChange,
  token,
  onSelectTemplate,
}: Props) {
  const [templates, setTemplates] = useState<CatalogOption[]>([]);

  useEffect(() => {
    let mounted = true;
    import("@/lib/api").then(({ api }) => {
      api.getTemplates(token).then((r: { templates: CatalogOption[] }) => {
        if (mounted) setTemplates(r.templates || []);
      }).catch(() => { /* ignore */ });
    });
    return () => { mounted = false; };
  }, [token]);
  return (
    <div className="match-details-form">
      <h2 className="section-title">Step 2: Define Agreement Details</h2>

      <div className="template-banner">
        <p>Template: <strong>{matchedTemplateName}</strong></p>
        {templates.length > 0 && (
          <div style={{ marginTop: 8 }}>
            <label style={{ fontSize: 12, color: "var(--text-muted)" }}>Quick select template</label>
            <select
              onChange={(e) => {
                const opt = templates.find((template) => template.id === e.target.value);
                if (opt && onSelectTemplate) onSelectTemplate(opt.id, opt.label);
              }}
            >
              <option value="">Choose template</option>
              {templates.map((t) => (
                <option key={t.id} value={t.id}>{t.label}</option>
              ))}
            </select>
          </div>
        )}
      </div>

      <div className="field">
        <label>Intent *</label>
        <select value={value.intent} onChange={(e) => onChange("intent", e.target.value)}>
          <option value="">Select intent</option>
          {intents.map((i) => (
            <option key={i.id} value={i.id}>{i.label}</option>
          ))}
        </select>
      </div>

      <div className="field-row">
        <div className="field">
          <label>Who is Party A? *</label>
          <select value={value.party_a_role} onChange={(e) => onChange("party_a_role", e.target.value)}>
            <option value="">Select party A role</option>
            {partyARoles.map((r) => (
              <option key={r} value={r}>{r}</option>
            ))}
          </select>
        </div>
        <div className="field">
          <label>Who is Party B? *</label>
          <select value={value.party_b_role} onChange={(e) => onChange("party_b_role", e.target.value)}>
            <option value="">Select party B role</option>
            {partyBRoles.map((r) => (
              <option key={r} value={r}>{r}</option>
            ))}
          </select>
        </div>
      </div>

      <style jsx>{`
        .match-details-form { display: flex; flex-direction: column; gap: 1rem; }
        .section-title { font-size: 1.1rem; margin-bottom: 0.25rem; }
        .template-banner {
          background: var(--bg-secondary, #f5f5f5);
          padding: 1rem;
          border-radius: 0.5rem;
          margin-bottom: 0.5rem;
        }
        .template-banner p { margin: 0; font-size: 0.95rem; }
        .field { display: flex; flex-direction: column; gap: 0.35rem; flex: 1; }
        .field-row { display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; }
        .field label { font-size: 0.85rem; color: var(--text-muted); font-weight: 500; }
        @media (max-width: 768px) { .field-row { grid-template-columns: 1fr; } }
      `}</style>
    </div>
  );
}
