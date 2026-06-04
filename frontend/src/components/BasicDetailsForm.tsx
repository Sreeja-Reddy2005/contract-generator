"use client";

export interface BasicDetails {
  contract_name: string;
  category: string;
  approval_workflow: string;
  timezone: string;
  jurisdiction: string;
}

interface CatalogOption {
  id: string;
  label: string;
}

interface Props {
  value: BasicDetails;
  categories: CatalogOption[];
  onChange: (field: keyof BasicDetails, value: string) => void;
}

export function BasicDetailsForm({
  value,
  categories,
  onChange,
}: Props) {
  return (
    <div className="basic-details-form">
      <h2 className="section-title">Step 1: Select Contract Type</h2>

      <div className="field">
        <label>Contract Name</label>
        <input
          placeholder="E.g. Master Service Agreement"
          value={value.contract_name}
          onChange={(e) => onChange("contract_name", e.target.value)}
        />
      </div>

      <div className="field">
        <label>Category *</label>
        <select value={value.category} onChange={(e) => onChange("category", e.target.value)}>
          <option value="">Select a category</option>
          {categories.map((c) => (
            <option key={c.id} value={c.id}>{c.label}</option>
          ))}
        </select>
      </div>

      <div className="field-row">
        <div className="field">
          <label>Approval Workflow</label>
          <select
            value={value.approval_workflow}
            onChange={(e) => onChange("approval_workflow", e.target.value)}
          >
            <option value="">Select</option>
            <option value="standard">Standard Review</option>
            <option value="legal_only">Legal Team Only</option>
            <option value="manager_legal">Manager + Legal</option>
          </select>
        </div>
        <div className="field">
          <label>Contract Scheduler Time Zone</label>
          <select value={value.timezone} onChange={(e) => onChange("timezone", e.target.value)}>
            <option value="org">Always My Organization&apos;s Time Zone</option>
            <option value="utc">UTC</option>
            <option value="local">Local Time Zone</option>
          </select>
        </div>
      </div>

      <div className="field">
        <label>Jurisdiction / Governing Law</label>
        <input
          placeholder="e.g. Delaware, California"
          value={value.jurisdiction}
          onChange={(e) => onChange("jurisdiction", e.target.value)}
        />
      </div>

      <style jsx>{`
        .basic-details-form { display: flex; flex-direction: column; gap: 1rem; }
        .section-title { font-size: 1.1rem; margin-bottom: 0.25rem; }
        .field { display: flex; flex-direction: column; gap: 0.35rem; flex: 1; }
        .field-row { display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; }
        .field label { font-size: 0.85rem; color: var(--text-muted); font-weight: 500; }
        @media (max-width: 768px) { .field-row { grid-template-columns: 1fr; } }
      `}</style>
    </div>
  );
}
