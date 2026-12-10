import { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import PageHeader from '../components/PageHeader.jsx';
import { SelectField, FormError } from '../components/Fields.jsx';
import KpiCard from '../components/KpiCard.jsx';
import Icon from '../components/Icon.jsx';
import * as api from '../api/endpoints.js';
import { useAppData } from '../context/AppDataContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { errorMessage, fieldErrors, ApiError } from '../api/client.js';
import { MAX_UPLOAD_MB } from '../config.js';
import { validateUploadFile, inspectCsv, validateMapping } from '../utils/validation.js';
import { REQUIRED_UPLOAD_FIELDS, OPTIONAL_UPLOAD_FIELDS, UPLOAD_FIELD_LABELS } from '../utils/constants.js';
import { formatBytes, formatDate, formatNumber } from '../utils/format.js';

export default function UploadPage() {
  const { markets, market, setSelectedCity } = useAppData();
  const toast = useToast();
  const navigate = useNavigate();
  const inputRef = useRef(null);

  const [country, setCountry] = useState(market?.country_code || '');
  const [city, setCity] = useState('');
  const [file, setFile] = useState(null);
  const [columns, setColumns] = useState([]);
  const [fileError, setFileError] = useState(null);
  const [marketErrors, setMarketErrors] = useState({});
  const [dragOver, setDragOver] = useState(false);
  const [progress, setProgress] = useState(null);
  const [uploadError, setUploadError] = useState(null);
  const [report, setReport] = useState(null);
  const [mapping, setMapping] = useState({});
  const [mappingErrors, setMappingErrors] = useState({});
  const [mappingStatus, setMappingStatus] = useState(null);
  const [confirming, setConfirming] = useState(false);
  const [lateConfirmed, setLateConfirmed] = useState(false);

  const cities = markets.find((m) => m.country_code === country)?.cities || [];
  const uploading = progress !== null;

  const resetAfterFile = () => {
    setReport(null);
    setMapping({});
    setMappingErrors({});
    setMappingStatus(null);
    setUploadError(null);
    setLateConfirmed(false);
  };

  const pickFile = async (f) => {
  resetAfterFile();
  setColumns([]);
  setFile(null);
  setFileError(null);

  const err = validateUploadFile(f, MAX_UPLOAD_MB);

  if (err) {
    setFileError(err);
    return;
  }

  try {
    const info = await inspectCsv(f);

    if (info.error) {
      setFileError(info.error);
      return;
    }

    if (!info.columns || info.columns.length === 0) {
      setFileError('No columns were found in this file.');
      return;
    }

    setFile(f);
    setColumns(info.columns);
  } catch (error) {
    console.error('File inspection failed:', error);
    setFileError('Could not inspect this CSV file. Please check its contents.');
  }
};

  const onDrop = (e) => {
    e.preventDefault();
    setDragOver(false);
    const files = e.dataTransfer?.files;
    if (!files || !files.length) return;
    if (files.length > 1) {
      setFileError('Please drop one file at a time.');
      return;
    }
    pickFile(files[0]);
  };

  const upload = async () => {
  const mErr = {};

  if (!country) {
    mErr.country_code = 'Please choose a country.';
  }

  if (city && !cities.includes(city)) {
    mErr.city = 'Please choose a city in the selected country.';
  }

  setMarketErrors(mErr);

  const fErr = validateUploadFile(file, MAX_UPLOAD_MB);

  if (fErr) {
    setFileError(fErr);
  }

  if (Object.keys(mErr).length || fErr || uploading) {
    return;
  }

  resetAfterFile();
  setProgress(0);

  
    try {
      const res = await api.uploadFile({ file, country_code: country, city }, setProgress);
      setReport(res);
      setSelectedCity(city);
      // Pre-fill mapping from columns_detected, keeping only columns that exist in the file.
      
// columns_detected is an array of column names, not an object.
const detected = Array.isArray(res?.columns_detected)
  ? res.columns_detected
  : [];

const aliases = {
  date: ['date', 'sale_date', 'transaction_date', 'order_date'],
  store_nbr: ['store_nbr', 'store', 'store_id', 'shop_id', 'branch_id'],
  family: ['family', 'product', 'product_name', 'item', 'item_name', 'category', 'sku'],
  sales: ['sales', 'quantity', 'qty', 'units_sold', 'quantity_sold', 'sales_quantity'],
  onpromotion: ['onpromotion', 'promotion', 'discount'],
  current_price: ['current_price', 'selling_price', 'price', 'unit_price'],
  unit_cost: ['unit_cost', 'purchase_price', 'cost', 'cost_price'],
  current_stock: ['current_stock', 'stock', 'stock_quantity', 'inventory', 'available_stock'],
  lead_time_days: ['lead_time_days', 'lead_time'],
  pack_size: ['pack_size', 'package_size'],
  supplier_name: ['supplier_name', 'supplier', 'vendor'],
};

const next = {};

for (const field of [...REQUIRED_UPLOAD_FIELDS, ...OPTIONAL_UPLOAD_FIELDS]) {
  const match = detected.find((column) =>
    aliases[field]?.includes(String(column).trim().toLowerCase())
  );

  next[field] = match || null;
}

setMapping(next);

    } catch (err) {
      setMarketErrors(fieldErrors(err));
      if (err instanceof ApiError && (err.status === 413 || err.status === 415)) setFileError(errorMessage(err));
      else setUploadError(err);
    } finally {
      setProgress(null);
    }
  };

  const setMap = (field, col) => {
    setMapping((m) => ({ ...m, [field]: col || null }));
    setMappingStatus(null);
    setMappingErrors({});
  };

  const confirm = async () => {
    const errs = validateMapping(mapping);
    setMappingErrors(errs);
    if (Object.keys(errs).length || confirming) return;
    setConfirming(true);
    try {
      const res = await api.confirmMapping({ upload_id: report.upload_id, mapping });
      setMappingStatus(res?.status || null);
      if (res?.status === 'needs_fix') {
        const fe = {};
        for (const e of res.errors || []) if (e?.field && !fe[e.field]) fe[e.field] = e.message;
        setMappingErrors(fe);
      } else if (res?.status === 'ready') {
        toast.success('Column mapping confirmed. Your data is ready.');
      }
    } catch (err) {
      setMappingErrors(fieldErrors(err));
      toast.error(errorMessage(err));
    } finally {
      setConfirming(false);
    }
  };

  const late = Array.isArray(report?.late_opening_stores) ? report.late_opening_stores : [];
  const hasLateWarning = (report?.warnings || []).some((w) => w.code === 'LATE_OPENING') || late.length > 0;
  const mappingValid = report && Object.keys(validateMapping(mapping)).length === 0;
  const canContinue = mappingValid && mappingStatus === 'ready' && (!hasLateWarning || lateConfirmed);
  const usedColumns = new Set(Object.values(mapping).filter(Boolean));

  return (
    <>
      <PageHeader title="Upload and setup" description="Bring in your sales data. We will tell you honestly what we found." />

      <section className="card stack-16" aria-labelledby="step1">
        <h2 id="step1" className="section-title">
          <span className="step-num small-num">1</span> Market and file
        </h2>
        <div className="grid-2">
  <SelectField
    label="Country"
    value={country}
    onChange={(e) => {
      setCountry(e.target.value);
      setCity('');
      setMarketErrors({});
    }}
    placeholder="Choose a country"
    options={markets.map((m) => ({
      value: m.country_code,
      label: m.country_name,
    }))}
    error={marketErrors.country_code}
    required
  />

  <SelectField
    label="City"
    value={city}
    onChange={(e) => {
      setCity(e.target.value);
      setMarketErrors({});
    }}
    disabled={!country}
    placeholder={country ? 'Choose a city (optional)' : 'Choose a country first'}
    options={cities.map((c) => ({
      value: c,
      label: c,
    }))}
    error={marketErrors.city}
  />
</div>

        <div
          className={`dropzone ${dragOver ? 'is-over' : ''} ${fileError ? 'has-error' : ''}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={onDrop}
        >
          <Icon name="upload" size={28} />
          <p>
            <strong>Drag and drop your CSV here</strong> or
          </p>
          <button type="button" className="btn btn-secondary" onClick={() => inputRef.current?.click()} disabled={uploading}>
            Choose a file
          </button>
          <input
            ref={inputRef}
            type="file"
            accept=".csv,text/csv"
            className="sr-only"
            tabIndex={-1}
            aria-label="CSV file"
            onChange={(e) => {
              if (e.target.files?.[0]) pickFile(e.target.files[0]);
              e.target.value = ''; // allow choosing the same file again
            }}
          />
          <p className="small muted">One CSV file, UTF-8, commas between values, header row first. Up to {MAX_UPLOAD_MB} MB.</p>
          <p className="small muted">
            Needs columns for date, store, product family and sales. Price, cost, stock, lead time, pack size and supplier are optional.
          </p>
        </div>
        {fileError && (
          <p className="field-error" role="alert">
            {fileError}
          </p>
        )}
        {file && (
          <div className="file-chip">
            <Icon name="file" />
            {/* File name shown as plain text only */}
            <span className="file-name">{file.name}</span>
            <span className="muted small">{formatBytes(file.size)}</span>
            <span className="muted small">{columns.length} columns found</span>
          </div>
        )}
        {uploading && (
          <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress} aria-label="Upload progress">
            <div className="progress-bar" style={{ width: `${progress}%` }} />
            <span className="small">{progress < 100 ? `Uploading... ${progress}%` : 'Checking your data...'}</span>
          </div>
        )}
        {uploadError && <FormError message={errorMessage(uploadError)} />}
        <div>
          <button type="button" className="btn btn-primary" onClick={upload} disabled={!file || !country || uploading}>
            {uploading ? 'Uploading...' : report ? 'Upload again' : 'Upload and check'}
          </button>
        </div>
      </section>

      {report && (
        <>
          <section className="card stack-16" aria-labelledby="step2">
            <h2 id="step2" className="section-title">
              <span className="step-num small-num">2</span> What we found in {report.file_name || file?.name}
            </h2>
            <div className="kpi-grid">
              <KpiCard label="Rows" value={formatNumber(report.rows)} />
              <KpiCard label="Date range" value={<span className="kpi-value-small">{formatDate(report.date_min)} – {formatDate(report.date_max)}</span>} />
              <KpiCard label="Stores" value={formatNumber(report.stores_count)} />
              <KpiCard label="Product families" value={formatNumber(report.families_count)} />
              <KpiCard label="Missing values" value={formatNumber(report.missing_values)} />
            </div>

            {(report.warnings || []).length > 0 && (
              <div>
                <h3 className="subsection-title">Warnings</h3>
                <ul className="warning-list">
                  {report.warnings.map((w, i) => (
                    <li key={`${w.code}-${i}`} className="banner banner-warning">
                      <Icon name="alert" />
                      <span>
                        <strong>{w.code}</strong> {w.store_nbr != null && <span className="muted">· Store {w.store_nbr} · </span>}
                        {w.message}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {hasLateWarning && late.length > 0 && (
              <div className="late-box">
                <h3 className="subsection-title">Stores that opened late</h3>
                <p className="muted small">These stores have no sales before the date shown. We will only use data from that date onward.</p>
                <table className="table table-compact">
                  <thead>
                    <tr>
                      <th scope="col">Store</th>
                      <th scope="col">First sale</th>
                    </tr>
                  </thead>
                  <tbody>
                    {late.map((s) => (
                      <tr key={s.store_nbr}>
                        <td>Store {s.store_nbr}</td>
                        <td>{formatDate(s.first_sale_date)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <label className="checkbox">
                  <input type="checkbox" checked={lateConfirmed} onChange={(e) => setLateConfirmed(e.target.checked)} />
                  <span>Yes, these stores opened on these dates.</span>
                </label>
              </div>
            )}
          </section>

          <section className="card stack-16" aria-labelledby="step3">
            <h2 id="step3" className="section-title">
              <span className="step-num small-num">3</span> Match your columns
            </h2>
            <p className="muted">Tell us which column in your file holds each piece of information. Each column can be used only once.</p>
            <div className="mapping-grid">
              {[...REQUIRED_UPLOAD_FIELDS, ...OPTIONAL_UPLOAD_FIELDS].map((field) => {
                const required = REQUIRED_UPLOAD_FIELDS.includes(field);
                return (
                  <SelectField
                    key={field}
                    label={`${UPLOAD_FIELD_LABELS[field]} (${field})`}
                    value={mapping[field] || ''}
                    onChange={(e) => setMap(field, e.target.value)}
                    placeholder={required ? 'Choose a column' : 'Not in my file (use default)'}
                    options={columns.map((c) => ({ value: c, label: c, disabled: usedColumns.has(c) && mapping[field] !== c }))}
                    error={mappingErrors[field]}
                    required={required}
                  />
                );
              })}
            </div>
            <div className="row gap-12 wrap">
              <button type="button" className="btn btn-secondary" onClick={confirm} disabled={confirming || !mappingValid}>
                {confirming ? 'Checking...' : 'Confirm mapping'}
              </button>
              {mappingStatus === 'ready' && (
                <span className="text-low row gap-4">
                  <Icon name="check" /> Ready
                </span>
              )}
              {mappingStatus === 'needs_fix' && (
                <span className="text-high row gap-4" role="alert">
                  <Icon name="alert" /> Some fields need fixing
                </span>
              )}
            </div>
          </section>

          <div className="row space-between wrap gap-12">
            <p className="muted small">
              {!mappingValid
                ? 'Match the four required columns to continue.'
                : mappingStatus !== 'ready'
                ? 'Confirm the mapping to continue.'
                : hasLateWarning && !lateConfirmed
                ? 'Confirm the late-opening stores to continue.'
                : 'All set.'}
            </p>
            <button type="button" className="btn btn-primary btn-large" disabled={!canContinue} onClick={() => navigate('/')}>
              Continue to dashboard <Icon name="right" />
            </button>
          </div>
        </>
      )}
    </>
  );
}
