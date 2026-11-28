import { useEffect, useId, useRef, useState } from "react";
import { uploadCapability } from "../api";
import type { CapabilityDTO } from "../models";
import { getErrorMessage } from "../schema";

export interface UploadDialogProps {
  open: boolean;
  mode: "upload" | "update";
  onClose: () => void;
  onUploaded: (capability: CapabilityDTO) => void;
}

export function UploadDialog({ open, mode, onClose, onUploaded }: UploadDialogProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const inputId = useId();
  const titleId = useId();

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog === null) {
      return;
    }

    if (open) {
      setSelectedFile(null);
      setError(null);
      setSubmitting(false);
      if (fileInputRef.current !== null) {
        fileInputRef.current.value = "";
      }
      if (typeof dialog.showModal === "function") {
        if (!dialog.open) {
          dialog.showModal();
        }
      } else {
        dialog.setAttribute("open", "");
      }
    } else if (typeof dialog.close === "function") {
      if (dialog.open) {
        dialog.close();
      }
    } else {
      dialog.removeAttribute("open");
    }
  }, [open]);

  async function submitPackage(): Promise<void> {
    if (selectedFile === null) {
      setError("Please select a .zip capability package.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const capability = await uploadCapability(selectedFile);
      onUploaded(capability);
      onClose();
    } catch (err: unknown) {
      setError(getErrorMessage(err, "Upload failed."));
    } finally {
      setSubmitting(false);
    }
  }

  const headingText = mode === "update" ? "Update Package" : "Upload Capability";

  return (
    <dialog
      ref={dialogRef}
      className="modal-dialog"
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        if (!submitting) {
          onClose();
        }
      }}
    >
      <div className="modal-header">
        <h2 id={titleId}>{headingText}</h2>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={onClose}
          disabled={submitting}
          aria-label="Close dialog"
        >
          Close
        </button>
      </div>

      <form
        className="modal-form"
        onSubmit={(event) => {
          event.preventDefault();
          void submitPackage();
        }}
      >
        <div className="form-field">
          <label htmlFor={inputId}>Capability Package (.zip)</label>
          <input
            ref={fileInputRef}
            id={inputId}
            name="file"
            type="file"
            accept=".zip,application/zip"
            required
            disabled={submitting}
            onChange={(event) => {
              const file = event.target.files?.[0] ?? null;
              setSelectedFile(file);
              setError(null);
            }}
          />
          <p className="field-help">
            Archive must contain manifest.json, Python entrypoint, and optional requirements.txt.
          </p>
        </div>

        {error !== null && (
          <div className="error-banner" role="alert">
            {error}
          </div>
        )}

        <div className="modal-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={onClose}
            disabled={submitting}
          >
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={submitting}>
            {submitting ? "Uploading..." : headingText}
          </button>
        </div>
      </form>
    </dialog>
  );
}
