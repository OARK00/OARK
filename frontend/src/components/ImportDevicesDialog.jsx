import { useEffect, useState } from "react";
import api from "../api/client";
import { getErrorMessage, isNoAnswer } from "../api/errors";
import { IMPORT_MAX, IMPORT_TIMEOUT_MS, findProblems, parseNames, secretsCsv, toBatches } from "./deviceImport";
import { takenKeys } from "./names";

function download(text, filename) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

// Many units of one product from a CSV. The browser sends the names in
// batches; the server answers each batch with its IDs and secrets, which are
// kept only here and in the file the person downloads.
export default function ImportDevicesDialog({ product, onImported, onClose }) {
  const [taken, setTaken] = useState(null);
  const [fileName, setFileName] = useState("");
  const [names, setNames] = useState([]);
  const [problems, setProblems] = useState([]);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState([]);
  const [finished, setFinished] = useState(false);
  const [downloaded, setDownloaded] = useState(false);
  // Named once, when the dialog opens, so the name on screen is always the
  // name of the saved file, even if midnight passes in between.
  const [filename] = useState(
    () => `${product.name.replace(/[^\w-]+/g, "-")}-devices-${new Date().toISOString().slice(0, 10)}.csv`
  );

  // Names are one per company, not per product, so check against them all.
  useEffect(() => {
    let active = true;
    api.get("/devices").then(
      ({ data }) => active && setTaken(takenKeys(data.map((d) => d.name))),
      (err) => active && setError(getErrorMessage(err, "Could not load your devices"))
    );
    return () => {
      active = false;
    };
  }, []);

  async function chooseFile(e) {
    const file = e.target.files[0];
    // Without the company's names the check would wave every name through.
    if (!file || !taken) return;
    const read = parseNames(await file.text());
    setFileName(file.name);
    setNames(read);
    setProblems(findProblems(read, taken));
    setError(null);
  }

  function save(devices) {
    download(secretsCsv(devices), filename);
    setDownloaded(true);
  }

  async function runImport() {
    setBusy(true);
    setError(null);
    const done = [];
    for (const batch of toBatches(names)) {
      try {
        // A lost answer loses these secrets, so wait longer than usual.
        const { data } = await api.post(
          "/devices/import",
          { product_id: product.id, names: batch },
          { timeout: IMPORT_TIMEOUT_MS }
        );
        done.push(...data.devices);
        setCreated([...done]);
      } catch (err) {
        setError(
          isNoAnswer(err)
            ? `No answer for "${batch[0]}" to "${batch.at(-1)}". These ${batch.length} devices may have been created ` +
                "without their secrets reaching you. Look for them in the Devices list, delete them, and import them again."
            : getErrorMessage(err, "Could not create this batch")
        );
        break;
      }
    }
    setBusy(false);
    setFinished(true);
    if (done.length) {
      save(done);
      onImported();
    }
  }

  function close() {
    if (created.length && !downloaded) return;
    onClose();
  }

  const ready = taken && names.length > 0 && problems.length === 0;
  const left = names.length - created.length;

  return (
    <div className="modal-overlay">
      <div className="modal-card wizard-card" role="dialog" aria-modal="true" aria-labelledby="import-title">
        <h3 id="import-title">Import devices</h3>

        {!busy && !finished && (
          <>
            <p>
              Add many units of <b>{product.name}</b> at once. Upload a CSV file with one device name per line, up to{" "}
              {IMPORT_MAX}. A first line such as <code>name</code> is skipped.
            </p>
            <label className="import-file">
              <input type="file" accept=".csv,.txt,text/csv,text/plain" onChange={chooseFile} disabled={!taken} />
            </label>
            {fileName && problems.length === 0 && names.length > 0 && (
              <p className="notice">
                <b>{names.length}</b> {names.length === 1 ? "device" : "devices"} found in {fileName}: {names.slice(0, 3).join(", ")}
                {names.length > 3 ? ", …" : ""}
              </p>
            )}
            {problems.length > 0 && (
              <div className="error">
                Fix the file and choose it again. Nothing has been created.
                <ul className="import-problems">
                  {problems.slice(0, 8).map((p) => (
                    <li key={p}>{p}</li>
                  ))}
                  {problems.length > 8 && <li>And {problems.length - 8} more.</li>}
                </ul>
              </div>
            )}
          </>
        )}

        {(busy || finished) && (
          <>
            <div className="import-progress" role="progressbar" aria-valuemin={0} aria-valuemax={names.length} aria-valuenow={created.length}>
              <span style={{ width: `${(created.length / names.length) * 100}%` }} />
            </div>
            <p>
              {busy ? "Creating devices… " : ""}
              <b>{created.length}</b> of {names.length} created.
            </p>
          </>
        )}

        {finished && created.length > 0 && (
          <p className="notice">
            The file <b>{filename}</b> holds each device's ID and secret. <b>This is the only copy of the secrets</b>: keep
            it private and give it to whoever loads the boards. A lost secret can be replaced with Reset credentials.
          </p>
        )}
        {finished && left > 0 && created.length > 0 && (
          <p className="notice">
            {left} {left === 1 ? "device was" : "devices were"} not created. Remove the created names from the file and import
            the rest again.
          </p>
        )}
        {error && <div className="error">{error}</div>}

        <div className="modal-actions">
          {finished ? (
            <>
              {created.length > 0 && (
                <button type="button" className="ghost-button" onClick={() => save(created)}>
                  Download again
                </button>
              )}
              <button type="button" className="primary-button" onClick={close} disabled={created.length > 0 && !downloaded}>
                Done
              </button>
            </>
          ) : (
            <>
              <button type="button" className="ghost-button" onClick={onClose} disabled={busy}>
                Cancel
              </button>
              <button type="button" className="primary-button" onClick={runImport} disabled={!ready || busy}>
                {busy ? "Creating…" : names.length ? `Create ${names.length} devices` : "Create devices"}
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
