"use client";

import { useCallback, useState } from "react";
import { useDropzone } from "react-dropzone";
import { useAuthToken } from "@/hooks/useAuthToken";
import { api } from "@/lib/api";
import styles from "./ingest.module.css";

export default function IngestPage() {
  const { token, refreshToken, isAuthenticated, loginWithRedirect } = useAuthToken();
  const [displayName, setDisplayName] = useState("");
  const [category, setCategory] = useState("");
  const [description, setDescription] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<{
    document_type_id: string;
    clauses_extracted: number;
    placeholders_detected: string[];
    message: string;
  } | null>(null);
  const [error, setError] = useState("");
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);

  const onDrop = useCallback(
    async (files: File[]) => {
      if (!files.length) return;
      setError("");
      setLoading(true);
      setSelectedFiles(files);
      const t = await refreshToken();
      if (!t) {
        loginWithRedirect();
        return;
      }

      const formData = new FormData();
      formData.append("file", files[0]);
      for (let i = 1; i < files.length; i += 1) {
        formData.append("policy_files", files[i]);
      }
      if (displayName) formData.append("display_name", displayName);
      if (category) formData.append("category", category);
      if (description) formData.append("description", description);

      try {
        const res = await api.ingest(t, formData);
        setResult(res as typeof result);
      } catch (e) {
        setError(e instanceof Error ? e.message : "Ingestion failed");
      } finally {
        setLoading(false);
      }
    },
    [refreshToken, displayName, category, description, loginWithRedirect],
  );

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: {
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document": [".docx"],
      "application/pdf": [".pdf"],
      "text/plain": [".txt"],
      "text/markdown": [".md"],
    },
    maxFiles: 5,
    disabled: loading || !isAuthenticated,
  });

  if (!isAuthenticated) {
    return (
      <div className={styles.center}>
        <p>Please sign in to upload templates.</p>
        <button className="btn-primary" onClick={() => loginWithRedirect()}>
          Sign In
        </button>
      </div>
    );
  }

  return (
    <div>
      <h1 className={styles.title}>Upload Legal Template</h1>
      <p className={styles.subtitle}>
        Upload any DOCX, PDF, TXT or MD template file. You can also include one
        or more policy documents together with the primary template.
      </p>

      <div className="card">
        <div className={styles.metaGrid}>
          <div>
            <label>Display Name (optional)</label>
            <input
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="e.g. Delaware Mutual NDA"
            />
          </div>
          <div>
            <label>Category (optional)</label>
            <input
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              placeholder="e.g. NDA, MSA, Employment"
            />
          </div>
          <div className={styles.fullWidth}>
            <label>Description (optional)</label>
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Brief description for your team"
            />
          </div>
        </div>

        <div
          {...getRootProps()}
          className={`${styles.dropzone} ${isDragActive ? styles.active : ""}`}
        >
          <input {...getInputProps()} />
          {loading ? (
            <p>Processing document...</p>
          ) : isDragActive ? (
            <p>Drop the file here...</p>
          ) : (
            <p>Drag & drop a DOCX or PDF, or click to browse</p>
          )}
        </div>

        {selectedFiles.length > 0 && (
          <div className={styles.fileList}>
            <strong>Selected files:</strong>
            <ul>
              {selectedFiles.map((file) => (
                <li key={file.name}>{file.name}</li>
              ))}
            </ul>
          </div>
        )}

        {error && <div className={styles.error}>{error}</div>}

        {result && (
          <div className={styles.success}>
            <h3>Ingestion Complete</h3>
            <p>{result.message}</p>
            <ul>
              <li>Template ID: <code>{result.document_type_id}</code></li>
              <li>Clauses extracted: {result.clauses_extracted}</li>
              <li>
                Placeholders:{" "}
                {(result as { placeholders_detected?: string[] }).placeholders_detected?.join(", ") ||
                  "auto-detected"}
              </li>
            </ul>
            <a href="/" className="btn-primary" style={{ display: "inline-block", marginTop: "1rem" }}>
              Generate Contract →
            </a>
          </div>
        )}
      </div>
    </div>
  );
}
