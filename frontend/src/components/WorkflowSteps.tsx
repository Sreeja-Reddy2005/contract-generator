"use client";

const STEPS = [
  { id: "basic", label: "Basic Details" },
  { id: "requirements", label: "Requirements" },
  { id: "generate", label: "Assembly" },
  { id: "review", label: "Review" },
  { id: "export", label: "Export" },
];

interface Props {
  current: number;
}

export function WorkflowSteps({ current }: Props) {
  return (
    <div className="steps">
      {STEPS.map((step, i) => (
        <div
          key={step.id}
          className={`step ${i <= current ? "active" : ""} ${i < current ? "done" : ""}`}
        >
          <span className="num">{i + 1}</span>
          <span>{step.label}</span>
        </div>
      ))}
      <style jsx>{`
        .steps { display: flex; gap: 0.5rem; margin-bottom: 2rem; flex-wrap: wrap; }
        .step {
          flex: 1; min-width: 120px; display: flex; align-items: center; gap: 0.5rem;
          padding: 0.75rem 1rem; background: var(--surface); border: 1px solid var(--border);
          border-radius: var(--radius); font-size: 0.85rem; color: var(--text-muted);
        }
        .step.active { border-color: var(--accent); color: var(--text); }
        .step.done { border-color: var(--success); }
        .num {
          width: 1.5rem; height: 1.5rem; border-radius: 50%; background: var(--surface-elevated);
          display: flex; align-items: center; justify-content: center; font-size: 0.75rem; font-weight: 700;
        }
        .step.active .num { background: var(--accent); color: white; }
        .step.done .num { background: var(--success); color: white; }
      `}</style>
    </div>
  );
}
