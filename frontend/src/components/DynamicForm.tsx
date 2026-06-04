"use client";

import { PlaceholderField } from "@/types";
import styles from "./DynamicForm.module.css";

interface Props {
  fields: PlaceholderField[];
  values: Record<string, string>;
  onChange: (name: string, value: string) => void;
}

export function DynamicForm({ fields, values, onChange }: Props) {
  if (fields.length === 0) {
    return <p className={styles.empty}>No placeholders detected. Upload a template first.</p>;
  }

  return (
    <div className={styles.grid}>
      {fields.map((field) => (
        <div key={field.name} className={styles.field}>
          <label htmlFor={field.name}>
            {field.label || field.name}
            {field.required && <span className={styles.required}>*</span>}
          </label>
          {field.field_type === "date" ? (
            <input
              id={field.name}
              type="date"
              value={values[field.name] || field.default_value || ""}
              onChange={(e) => onChange(field.name, e.target.value)}
              required={field.required}
            />
          ) : field.field_type === "number" ? (
            <input
              id={field.name}
              type="number"
              value={values[field.name] || field.default_value || ""}
              onChange={(e) => onChange(field.name, e.target.value)}
              required={field.required}
            />
          ) : field.field_type === "email" ? (
            <input
              id={field.name}
              type="email"
              value={values[field.name] || field.default_value || ""}
              onChange={(e) => onChange(field.name, e.target.value)}
              required={field.required}
            />
          ) : (
            <input
              id={field.name}
              type="text"
              value={values[field.name] || field.default_value || ""}
              onChange={(e) => onChange(field.name, e.target.value)}
              required={field.required}
              placeholder={field.description}
            />
          )}
          {field.description && (
            <span className={styles.hint}>{field.description}</span>
          )}
        </div>
      ))}
    </div>
  );
}
