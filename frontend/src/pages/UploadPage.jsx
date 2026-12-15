import { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import PageHeader from '../components/PageHeader.jsx';
import { SelectField, TextField, FormError } from '../components/Fields.jsx';
import KpiCard from '../components/KpiCard.jsx';
import Icon from '../components/Icon.jsx';
import * as api from '../api/endpoints.js';
import { useAppData } from '../context/AppDataContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { errorMessage } from '../api/client.js';
import { MAX_UPLOAD_MB } from '../config.js';
import { formatBytes, formatNumber } from '../utils/format.js';

const ALLOWED_EXTENSIONS = new Set(['.csv', '.xlsx', '.xls', '.json', '.tsv']);
const MAX_FILES = 50;
const MAX_TOTAL_BYTES = 500 * 1024 * 1024;

const RELATIONSHIP_DECISION_VERSION = 2;

function defaultRelationshipDecisions(relationships, saved = {}, savedVersion = 0) {
  if (!Array.isArray(relationships)) return {};
  return Object.fromEntries(relationships.map((_, index) => [
    index,
    savedVersion === RELATIONSHIP_DECISION_VERSION && saved?.[index] === 'reject' ? 'reject' : 'approve',
  ]));
}

function displayError(error) {
  if (error && typeof error.message === 'string' && error.status === undefined) return error.message;
  return errorMessage(error);
}

const ROLE_OPTIONS = [
  { value: 'sales_history', label: 'Sales history' },
  { value: 'inventory', label: 'Current inventory / stock' },
  { value: 'pricing', label: 'Product pricing' },
  { value: 'orders', label: 'Order headers / invoices' },
  { value: 'sales_line_items', label: 'Order lines / sales line items' },
  { value: 'products', label: 'Product catalogue' },
  { value: 'customers', label: 'Customer records' },
  { value: 'suppliers', label: 'Supplier records' },
  { value: 'product_supplier', label: 'Product–supplier relationships' },
  { value: 'transactions', label: 'Daily transaction counts' },
  { value: 'holiday_calendar', label: 'Holiday / event calendar' },
  { value: 'oil_prices', label: 'External market time series' },
  { value: 'store_info', label: 'Store / branch information' },
  { value: 'promotions', label: 'Promotion schedule' },
  { value: 'purchase_orders', label: 'Purchase order headers' },
  { value: 'purchase_order_items', label: 'Purchase order line items' },
  { value: 'receipts', label: 'Goods receipts / deliveries' },
  { value: 'returns', label: 'Customer returns' },
  { value: 'stock_movements', label: 'Stock movement ledger' },
  { value: 'reference', label: 'Reference data (preserve for later)' },
  { value: 'ignore', label: 'Do not use in this dataset' },
];

const FIELD_OPTIONS = [
  { value: 'transaction_date', label: 'Transaction / sales date' },
  { value: 'product_id', label: 'Product ID / SKU / barcode' },
  { value: 'product_name', label: 'Product / item name' },
  { value: 'category', label: 'Product category' },
  { value: 'product_family', label: 'Product family' },
  { value: 'quantity_sold', label: 'Quantity / units sold' },
  { value: 'revenue', label: 'Revenue / sales amount' },
  { value: 'sales_measure', label: 'Generic sales value (units or revenue)' },
  { value: 'store_id', label: 'Store / branch / outlet ID' },
  { value: 'current_stock', label: 'Current stock / on-hand quantity' },
  { value: 'unit_price', label: 'Selling price / unit price' },
  { value: 'unit_cost', label: 'Purchase cost / unit cost' },
  { value: 'supplier_id', label: 'Supplier ID' },
  { value: 'supplier_name', label: 'Supplier / vendor name' },
  { value: 'lead_time_days', label: 'Supplier lead time (days)' },
  { value: 'pack_size', label: 'Pack size' },
  { value: 'discount', label: 'Discount / promotion' },
];

const ROLE_FIELDS = {
  sales_history: [
    'transaction_date', 'product_id', 'product_name', 'category', 'product_family', 'store_id',
    'quantity_sold', 'revenue', 'sales_measure', 'unit_price', 'unit_cost',
    'current_stock', 'supplier_name', 'lead_time_days', 'pack_size', 'discount',
  ],
  inventory: [
    'transaction_date', 'product_id', 'product_name', 'category', 'product_family', 'store_id', 'current_stock',
    'unit_cost', 'unit_price', 'supplier_name', 'lead_time_days', 'pack_size',
  ],
  pricing: [
    'product_id', 'product_name', 'category', 'product_family', 'store_id', 'unit_price',
    'unit_cost', 'supplier_name',
  ],
};

// Every source column receives a reviewable meaning, including columns that
// are descriptive/contextual and are not yet canonical processing inputs.
const COLUMN_MEANING_OPTIONS = [
  ...FIELD_OPTIONS,
  { value: 'transaction_count', label: 'Number of transactions' },
  { value: 'promotion_count', label: 'Number of promoted items' },
  { value: 'event_type', label: 'Event / holiday type' },
  { value: 'event_description', label: 'Event / record description' },
  { value: 'geographic_scope', label: 'Geographic scope / level' },
  { value: 'geographic_area', label: 'City / region / geographic area' },
  { value: 'external_factor', label: 'External business factor / market indicator' },
  { value: 'store_type', label: 'Store / outlet type' },
  { value: 'store_cluster', label: 'Store / location group or cluster' },
  { value: 'boolean_flag', label: 'Yes / no flag' },
  { value: 'time_of_day', label: 'Time of day' },
  { value: 'customer_id', label: 'Customer identifier' },
  { value: 'customer_name', label: 'Customer name' },
  { value: 'invoice_id', label: 'Invoice / order identifier' },
  { value: 'payment_method', label: 'Payment method' },
  { value: 'movement_type', label: 'Stock movement type' },
  { value: 'other_attribute', label: 'Other business attribute' },
  { value: 'delivery_status', label: 'Supplier delivery status' },
  { value: 'ordered_quantity', label: 'Quantity ordered' },
  { value: 'received_quantity', label: 'Quantity received' },
  { value: 'accepted_quantity', label: 'Quantity accepted' },
  { value: 'rejected_quantity', label: 'Quantity rejected' },
  { value: 'return_quantity', label: 'Quantity returned' },
  { value: 'quantity_change', label: 'Stock quantity change' },
  { value: 'return_reason', label: 'Return reason' },
  { value: 'subcategory', label: 'Product subcategory' },
  { value: 'brand', label: 'Brand' },
  { value: 'unit_of_measure', label: 'Unit of measure' },
  { value: 'customer_type', label: 'Customer type' },
  { value: 'customer_segment', label: 'Customer loyalty segment' },
  { value: 'status', label: 'Business status' },
  { value: 'sales_channel', label: 'Sales / campaign channel' },
  { value: 'supplier_type', label: 'Supplier type' },
  { value: 'currency', label: 'Currency' },
  { value: 'timezone', label: 'Time zone' },
  { value: 'price_reason', label: 'Price change reason' },
  { value: 'tax_rate', label: 'Tax rate' },
  { value: 'tax_amount', label: 'Tax amount' },
  { value: 'discount_amount', label: 'Discount amount' },
  { value: 'refund_amount', label: 'Refund amount' },
  { value: 'reorder_point', label: 'Reorder point' },
  { value: 'target_stock_days', label: 'Target stock cover days' },
  { value: 'shelf_life_days', label: 'Shelf life (days)' },
  { value: 'perishable', label: 'Perishable flag' },
  { value: 'payment_terms_days', label: 'Payment terms (days)' },
  { value: 'movement_reference_type', label: 'Movement reference type' },
  { value: 'reference_id', label: 'Source reference identifier' },
  { value: 'purchase_total', label: 'Purchase order line total' },
  { value: 'supplier_sku', label: 'Supplier-specific product code' },
  { value: 'store_name', label: 'Store / branch name' },
  { value: 'record_created_date', label: 'Record created / updated date' },
  { value: 'event_date', label: 'Event / calendar date' },
  { value: 'reference_date', label: 'External observation / reference date' },
  { value: 'cluster_id', label: 'Cluster / segment identifier' },
  { value: 'shipping_cost', label: 'Shipping / delivery cost' },
  { value: 'row_id', label: 'Unique row / line identifier' },
  { value: 'first_name', label: 'First name' },
  { value: 'last_name', label: 'Last name / surname' },
  { value: 'email', label: 'Email address' },
  { value: 'phone', label: 'Phone number' },
  { value: 'address', label: 'Postal address' },
  { value: 'minimum_order_quantity', label: 'Supplier minimum order quantity' },
  { value: 'supply_frequency_days', label: 'Supply frequency (days)' },
  { value: 'unknown_retained', label: 'Unknown — retain without using' },
];

const FIELD_LABELS = Object.fromEntries(
  FIELD_OPTIONS.map((item) => [item.value, item.label])
);
const SUPPORTED_FIELD_KEYS = new Set(FIELD_OPTIONS.map((item) => item.value));

function fileExtension(name) {
  const index = String(name || '').lastIndexOf('.');
  return index >= 0 ? name.slice(index).toLowerCase() : '';
}

function initialPlan(profile) {
  const roleCandidate = profile.role_candidates?.find(
    (candidate) => ['sales_history', 'inventory', 'pricing', 'orders', 'sales_line_items', 'products', 'customers', 'suppliers', 'product_supplier', 'transactions', 'holiday_calendar', 'oil_prices', 'store_info', 'promotions', 'purchase_orders', 'purchase_order_items', 'receipts', 'returns', 'stock_movements'].includes(candidate.role)
      && candidate.confidence >= 0.65
  );

  const mapping = {};
  const used = new Set();

  for (const column of profile.columns || []) {
    const best = column.candidate_meanings?.[0];
    if (
      !best ||
      !SUPPORTED_FIELD_KEYS.has(best.field) ||
      best.confidence < 0.70 ||
      column.requires_confirmation ||
      used.has(best.field)
    ) {
      continue;
    }
    if (Object.prototype.hasOwnProperty.call(mapping, best.field)) continue;
    mapping[best.field] = column.column_id;
    used.add(best.field);
  }

  const column_meanings = {};
  for (const column of profile.columns || []) {
    const best = column.candidate_meanings?.[0];
    column_meanings[column.column_id] = (
      best && best.confidence >= 0.70 && !column.requires_confirmation
        ? best.field
        : 'unknown_retained'
    );
  }

  return {
    role: roleCandidate?.role || 'reference',
    mapping,
    column_meanings,
    sales_measure: '',
    date_format: 'auto',
    single_location_confirmed: false,
  };
}

function capabilityTone(state) {
  if (state === 'Ready' || state === 'Supported') return 'text-low';
  if (state === 'Insufficient data') return 'text-high';
  return 'muted';
}

export default function UploadPage() {
  const { markets, setSelectedCity, uploadWorkflow, setUploadWorkflow, reloadAppData, data_source, date_max } = useAppData();
  const hasHistory = data_source === 'business_upload';
  const [appendHistory, setAppendHistory] = useState(() => new URLSearchParams(window.location.search).get('mode') === 'append');
  const toast = useToast();
  const location = useLocation();
  const routeNotice = location.state?.notice || null;
  const navigate = useNavigate();
  const fileInputRef = useRef(null);
  const folderInputRef = useRef(null);

  const [countryChoice, setCountryChoice] = useState('');
  const [otherCountryCode, setOtherCountryCode] = useState('');
  const [city, setCity] = useState('');
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [selectionMode, setSelectionMode] = useState('files');
  const [dragOver, setDragOver] = useState(false);
  const [fileError, setFileError] = useState('');
  const [pageError, setPageError] = useState('');
  const [busy, setBusy] = useState(false);
  const [datasetId, setDatasetId] = useState(() => uploadWorkflow?.datasetId || '');
  const [discovery, setDiscovery] = useState(() => uploadWorkflow?.discovery || null);
  const [plans, setPlans] = useState(() => uploadWorkflow?.plans || {});
  const [relationshipDecisions, setRelationshipDecisions] = useState(() => defaultRelationshipDecisions(
    uploadWorkflow?.discovery?.relationships,
    uploadWorkflow?.relationshipDecisions,
    uploadWorkflow?.relationshipDecisionVersion,
  ));
  const [confirmation, setConfirmation] = useState(() => uploadWorkflow?.confirmation || null);
  const [processing, setProcessing] = useState(() => uploadWorkflow?.processing || null);

  useEffect(() => {
    setUploadWorkflow({
      datasetId, discovery, plans, relationshipDecisions,
      relationshipDecisionVersion: RELATIONSHIP_DECISION_VERSION,
      confirmation, processing,
      countryChoice, otherCountryCode, city,
    });
  }, [datasetId, discovery, plans, relationshipDecisions, confirmation, processing, countryChoice, otherCountryCode, city, setUploadWorkflow]);

  useEffect(() => {
    if (!uploadWorkflow) return;
    if (uploadWorkflow.countryChoice) setCountryChoice(uploadWorkflow.countryChoice);
    if (uploadWorkflow.otherCountryCode) setOtherCountryCode(uploadWorkflow.otherCountryCode);
    if (uploadWorkflow.city) {
      setCity(uploadWorkflow.city);
      setSelectedCity(uploadWorkflow.city || null);
    }
  // Restore location fields once from the persisted workflow.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const countryCode = countryChoice === 'OTHER'
    ? otherCountryCode.trim().toUpperCase()
    : countryChoice;

  const totalBytes = useMemo(
    () => selectedFiles.reduce((sum, file) => sum + file.size, 0),
    [selectedFiles]
  );

  const isFolderWorkflow = selectionMode === 'folder' || selectedFiles.length > 1;

  const resetAnalysis = () => {
    setDatasetId('');
    setDiscovery(null);
    setPlans({});
    setRelationshipDecisions({});
    setConfirmation(null);
    setProcessing(null);
    setPageError('');
  };

  const prepareFiles = (fileList, mode = 'files') => {
    const files = Array.from(fileList || []).filter(
      (file) => file && !file.name.startsWith('.') && !file.name.startsWith('~$')
    );

    if (!files.length) {
      setFileError('Choose at least one supported data file.');
      return;
    }
    if (files.length > MAX_FILES) {
      setFileError(`Choose no more than ${MAX_FILES} files at once.`);
      return;
    }

    const invalid = files.find((file) => {
      const extension = fileExtension(file.name);
      return !ALLOWED_EXTENSIONS.has(extension) || file.size > MAX_UPLOAD_MB * 1024 * 1024;
    });
    if (invalid) {
      const extension = fileExtension(invalid.name);
      const message = !ALLOWED_EXTENSIONS.has(extension)
        ? `${invalid.name}: unsupported format. Use CSV, XLSX, XLS, JSON or TSV.`
        : `${invalid.name}: exceeds the ${MAX_UPLOAD_MB} MB per-file limit.`;
      setFileError(message);
      return;
    }

    const bytes = files.reduce((sum, file) => sum + file.size, 0);
    if (bytes > MAX_TOTAL_BYTES) {
      setFileError('The combined upload is larger than 500 MB. Select a smaller set of files.');
      return;
    }

    resetAnalysis();
    setFileError('');
    setSelectedFiles(files);
    setSelectionMode(mode);
  };

  const onDrop = (event) => {
    event.preventDefault();
    setDragOver(false);
    prepareFiles(event.dataTransfer?.files, 'files');
  };

  const uploadAndDiscover = async () => {
    if (!countryCode || countryCode.length !== 2) {
      setPageError('Choose a country or enter its two-letter ISO country code.');
      return;
    }
    if (!selectedFiles.length || busy) return;

    setBusy(true);
    setPageError('');
    setDiscovery(null);
    setConfirmation(null);
    setProcessing(null);

    try {
      const uploaded = await api.uploadFolder({
        files: selectedFiles,
        country_code: countryCode,
        city: city.trim(),
      });

      if (!uploaded?.dataset_id) {
        throw new Error('The server did not return a dataset ID.');
      }

      setDatasetId(uploaded.dataset_id);
      const result = await api.discoverDataset(uploaded.dataset_id);
      if (!Array.isArray(result?.files) || result.files.length === 0) {
        throw new Error('OptiStock did not return any inspected files.');
      }

      const nextPlans = {};
      result.files.forEach((profile) => {
        nextPlans[profile.upload_id] = initialPlan(profile);
      });

      setDiscovery(result);
      setPlans(nextPlans);
      setRelationshipDecisions(defaultRelationshipDecisions(result.relationships));
      toast.success(`Inspected ${result.files.length} file${result.files.length === 1 ? '' : 's'}. Review the detected columns below.`);
    } catch (error) {
      setPageError(displayError(error));
    } finally {
      setBusy(false);
    }
  };

  const updatePlan = (uploadId, changes) => {
    setPlans((current) => ({
      ...current,
      [uploadId]: {
        ...(current[uploadId] || {}),
        ...changes,
      },
    }));
    setConfirmation(null);
    setProcessing(null);
  };

  const updateColumnMeaning = (uploadId, columnId, meaning) => {
    setPlans((current) => {
      const previous = current[uploadId] || {};
      return {
        ...current,
        [uploadId]: {
          ...previous,
          column_meanings: { ...(previous.column_meanings || {}), [columnId]: meaning },
        },
      };
    });
    setConfirmation(null);
    setProcessing(null);
  };

  const updateFieldMapping = (uploadId, field, columnId) => {
    setPlans((current) => {
      const previous = current[uploadId] || {};
      const mapping = { ...(previous.mapping || {}) };
      if (columnId) mapping[field] = columnId;
      else delete mapping[field];
      return {
        ...current,
        [uploadId]: { ...previous, mapping },
      };
    });
    setConfirmation(null);
    setProcessing(null);
  };

  const confirmAndProcess = async () => {
    if (!datasetId || !discovery || busy) return;
    setBusy(true);
    setPageError('');
    setConfirmation(null);
    setProcessing(null);

    try {
      const body = {
        files: discovery.files.map((profile) => {
          const plan = plans[profile.upload_id] || initialPlan(profile);
          return {
            upload_id: profile.upload_id,
            role: plan.role,
            mapping: plan.mapping || {},
            column_meanings: plan.column_meanings || {},
            sales_measure: plan.sales_measure || null,
            date_format: plan.date_format || 'auto',
            single_location_confirmed: !!plan.single_location_confirmed,
          };
        }),
        relationship_decisions: (discovery.relationships || []).map((_, candidate_index) => ({
          candidate_index,
          decision: relationshipDecisions[candidate_index] || 'approve',
          reason: relationshipDecisions[candidate_index] === 'approve' ? 'Approved after reviewing the displayed key/value evidence.' : 'Not approved by the business user.',
        })),
      };

      const mapped = await api.confirmDatasetMapping(datasetId, body);
      setConfirmation(mapped);

      if (!mapped?.can_process) {
        toast.success('Your files were reviewed and preserved. No unsupported file was processed.');
        return;
      }

      const processed = await api.processDataset(datasetId, hasHistory && appendHistory ? 'append' : 'replace');
      setProcessing(processed);
      if (processed?.status !== 'processed') {
        throw new Error(processed?.message || 'Business data processing did not complete.');
      }

      if (processed?.history_merge?.status === 'appended') {
        toast.success(`Added to your history: ${processed.history_merge.history_start} – ${processed.history_merge.history_end}.`);
        if (processed.history_merge.warning) toast.error(processed.history_merge.warning);
      } else {
        toast.success('Your confirmed business data was processed successfully.');
      }
    } catch (error) {
      setPageError(displayError(error));
      toast.error(displayError(error));
    } finally {
      setBusy(false);
    }
  };

  const handleContinueToDashboard = async () => {
    if (processing?.status !== 'processed' || busy) return;

    setBusy(true);
    setPageError('');
    try {
      const response = await api.getMe();
      const user = response?.user || response;
      const hasBusinessData =
        user?.has_business_data === true ||
        user?.has_ready_upload === true ||
        user?.has_ready_inventory === true;

      if (!hasBusinessData) {
        throw new Error(
          'Processing finished, but the server has not confirmed usable business data yet. Please retry after checking the processing result.'
        );
      }

      await reloadAppData();
      navigate('/', { replace: true });
    } catch (error) {
      const message = displayError(error);
      setPageError(message);
      toast.error(message);
    } finally {
      setBusy(false);
    }
  };

  const canContinueToSalesWorkspace = processing?.status === 'processed';

  const updateCity = (value) => {
    setCity(value);
    setSelectedCity(value || null);
  };

  return (
    <>
      {routeNotice && (
        <div className="banner banner-warning" role="status" style={{ marginBottom: 16 }}>
          <span>{routeNotice}</span>
        </div>
      )}
      <PageHeader
        title="Upload and understand your business data"
        description="Upload the files your business already uses. OptiStock inspects every column, suggests what it means and asks you to confirm uncertain mappings before processing."
      />

      <section className="card stack-16" aria-labelledby="upload-step-one">
        <h2 id="upload-step-one" className="section-title">
          <span className="step-num small-num">1</span>
          Business location and files
        </h2>

        <div className="grid-2">
          <SelectField
            label="Country"
            value={countryChoice}
            onChange={(event) => {
              setCountryChoice(event.target.value);
              setOtherCountryCode('');
              setPageError('');
            }}
            placeholder="Choose a country"
            options={[
              ...markets.map((item) => ({ value: item.country_code, label: item.country_name })),
              { value: 'OTHER', label: 'Other country (enter ISO code)' },
            ]}
            required
          />

          {countryChoice === 'OTHER' ? (
            <TextField
              label="Two-letter country code"
              value={otherCountryCode}
              onChange={(event) => setOtherCountryCode(event.target.value.toUpperCase().slice(0, 2))}
              placeholder="e.g. DE, FR, BR"
              help="Use the ISO 3166-1 alpha-2 country code."
              required
            />
          ) : (
            <TextField
              label="City / business location"
              value={city}
              onChange={(event) => updateCity(event.target.value)}
              placeholder="City (optional)"
            />
          )}
        </div>

        {countryChoice === 'OTHER' && (
          <TextField
            label="City / business location"
            value={city}
            onChange={(event) => updateCity(event.target.value)}
            placeholder="City (optional)"
          />
        )}

        <div
          className={`dropzone ${dragOver ? 'is-over' : ''} ${fileError ? 'has-error' : ''}`}
          onDragOver={(event) => { event.preventDefault(); setDragOver(true); }}
          onDragLeave={() => setDragOver(false)}
          onDrop={onDrop}
        >
          <Icon name="upload" size={28} />
          <p><strong>Drag and drop your business data here</strong></p>
          <div className="row gap-12 wrap">
            <button type="button" className="btn btn-secondary" onClick={() => fileInputRef.current?.click()} disabled={busy}>
              Choose files
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => folderInputRef.current?.click()} disabled={busy}>
              Choose folder
            </button>
          </div>

          <input
            ref={fileInputRef}
            type="file"
            accept=".csv,.xlsx,.xls,.json,.tsv"
            multiple
            className="sr-only"
            tabIndex={-1}
            aria-label="Choose business data files"
            onChange={(event) => {
              if (event.target.files?.length) prepareFiles(event.target.files, 'files');
              event.target.value = '';
            }}
          />
          <input
            ref={folderInputRef}
            type="file"
            accept=".csv,.xlsx,.xls,.json,.tsv"
            webkitdirectory=""
            directory=""
            multiple
            className="sr-only"
            tabIndex={-1}
            aria-label="Choose a folder containing business data files"
            onChange={(event) => {
              if (event.target.files?.length) prepareFiles(event.target.files, 'folder');
              event.target.value = '';
            }}
          />
          <p className="small muted">Supported formats: CSV, XLSX, XLS, JSON and TSV.</p>
          <p className="small muted">Up to {MAX_FILES} files, {MAX_UPLOAD_MB} MB per file and 500 MB total.</p>
          <p className="small muted">You can upload sales, inventory, pricing, purchases, suppliers or other business records together.</p>
        </div>

        {fileError && <p className="field-error" role="alert">{fileError}</p>}

        {selectedFiles.length > 0 && (
          <div className="stack-8">
            <div className="row space-between wrap gap-8">
              <strong>{selectedFiles.length} file{selectedFiles.length === 1 ? '' : 's'} selected</strong>
              <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => { setSelectedFiles([]); resetAnalysis(); }}>
                Remove selection
              </button>
            </div>
            <ul className="stack-8">
              {selectedFiles.map((file, index) => (
                <li className="file-chip" key={`${file.name}-${index}`}>
                  <Icon name="file" />
                  <span className="file-name">{file.webkitRelativePath || file.name}</span>
                  <span className="muted small">{formatBytes(file.size)}</span>
                </li>
              ))}
            </ul>
            <p className="small muted">Total upload size: {formatBytes(totalBytes)}. {isFolderWorkflow ? 'Folder / multi-file discovery will inspect each file separately.' : 'The selected file will use the same discovery process as a folder upload.'}</p>
          </div>
        )}

        {pageError && <FormError message={pageError} />}

        <div>
          <button
            type="button"
            className="btn btn-primary"
            onClick={uploadAndDiscover}
            disabled={!selectedFiles.length || !countryCode || countryCode.length !== 2 || busy}
          >
            {busy ? 'Uploading and inspecting...' : 'Upload and inspect all columns'}
          </button>
        </div>
      </section>

      {discovery && (
        <>
          <section className="card stack-16" aria-labelledby="discovery-summary">
            <h2 id="discovery-summary" className="section-title">
              <span className="step-num small-num">2</span>
              What OptiStock discovered
            </h2>
            <div className="kpi-grid">
              <KpiCard label="Files inspected" value={formatNumber(discovery.files_inspected)} />
              <KpiCard label="Total source rows" value={formatNumber(discovery.total_rows)} />
              <KpiCard label="Possible relationships" value={formatNumber(discovery.relationships?.length || 0)} />
            </div>
            <p className="small muted">OptiStock profiles every non-empty column, checks suggested meanings against the actual values, and identifies safe relationships. Original files are preserved; nothing is joined or used for forecasts until validation and approval.</p>

            <h3 className="subsection-title">Data capabilities detected</h3>
            <div className="grid-2">
              {Object.entries(discovery.capabilities || {}).map(([key, capability]) => (
                <div className="file-chip" key={key}>
                  <div className="stack-4" style={{ flex: 1 }}>
                    <strong>{key.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())}</strong>
                    <span className={`small ${capabilityTone(capability.state)}`}>{capability.state}</span>
                    <span className="small muted">{capability.reason}</span>
                  </div>
                </div>
              ))}
            </div>
          </section>

          <section className="card stack-16" aria-labelledby="file-inspection">
            <h2 id="file-inspection" className="section-title">
              <span className="step-num small-num">3</span>
              Review every file and column
            </h2>
            <p className="muted">Check the suggested file purpose and column meanings. You can change any suggestion. Unknown columns remain in the original uploaded file.</p>

            {discovery.files.map((profile) => {
              const plan = plans[profile.upload_id] || initialPlan(profile);
              const visibleFields = ROLE_FIELDS[plan.role] || [];
              const usedColumns = new Set(Object.entries(plan.mapping || {}).filter(([, value]) => value).map(([, value]) => value));
              const needsStore = ['sales_history', 'inventory', 'pricing', 'orders', 'sales_line_items'].includes(plan.role);
              const needsProduct = ['sales_history', 'inventory', 'pricing'].includes(plan.role);
              const selectedStore = !!plan.mapping?.store_id || Object.values(plan.column_meanings || {}).includes('store_id');
              const hasGenericSales = !!plan.mapping?.sales_measure && !plan.mapping?.quantity_sold && !plan.mapping?.revenue;

              return (
                <article className="stack-16" key={profile.upload_id} style={{ borderTop: '1px solid var(--border, #ddd)', paddingTop: 16 }}>
                  <div className="row space-between wrap gap-12">
                    <div className="stack-4" style={{ minWidth: 0 }}>
                      <strong>{profile.file_name}</strong>
                      <span className="small muted">{formatNumber(profile.row_count)} rows · {profile.column_count} columns · {formatNumber(profile.duplicate_rows)} duplicate rows</span>
                      {profile.role_candidates?.length > 0 && (
                        <span className="small muted">Possible file purpose: {profile.role_candidates.slice(0, 3).map((item) => `${item.role.replaceAll('_', ' ')} (${Math.round(item.confidence * 100)}%)`).join(' · ')}</span>
                      )}
                    </div>
                    <div style={{ minWidth: 240 }}>
                      <SelectField
                        label="What kind of data is this?"
                        value={plan.role}
                        onChange={(event) => updatePlan(profile.upload_id, { role: event.target.value })}
                        options={ROLE_OPTIONS}
                      />
                    </div>
                  </div>

                  <div className="stack-8">
                    <h3 className="subsection-title">Automatic column understanding</h3>
                    <p className="small muted">Every column is pre-classified when its values provide enough evidence. Review or change only uncertain suggestions; everything else is retained automatically, including unknown columns.</p>
                  </div>
                  <div className="table-wrap">
                    <table className="table table-compact">
                      <thead>
                        <tr>
                          <th scope="col">Source column</th>
                          <th scope="col">Detected type</th>
                          <th scope="col">Sample values</th>
                          <th scope="col">Missing</th>
                          <th scope="col">Confirm meaning of this column</th>
                        </tr>
                      </thead>
                      <tbody>
                        {profile.columns.map((column) => {
                          const suggestions = column.candidate_meanings || [];
                          const best = suggestions[0];
                          const selectedMeaning = plan.column_meanings?.[column.column_id]
                            || column.suggested_meaning
                            || 'unknown_retained';
                          return (
                            <tr key={column.column_id}>
                              <td><strong>{column.column_name || '(blank heading)'}</strong></td>
                              <td>{column.inferred_type}</td>
                              <td className="small">{(column.sample_values || []).map((value) => String(value)).join(' · ') || '—'}</td>
                              <td>{column.missing_percent}%</td>
                              <td className="small">
                                <div className="stack-4" style={{ minWidth: 210 }}>
                                  <select
                                    className="input"
                                    value={selectedMeaning}
                                    aria-label={`Meaning for ${column.column_name || `column ${column.source_index + 1}`}`}
                                    onChange={(event) => updateColumnMeaning(profile.upload_id, column.column_id, event.target.value)}
                                  >
                                    {COLUMN_MEANING_OPTIONS.map((option) => (
                                      <option key={option.value} value={option.value}>{option.label}</option>
                                    ))}
                                  </select>
                                  {best && (
                                    <span className="small muted">
                                      Model suggestion: {best.label} ({Math.round(best.confidence * 100)}%)
                                      {column.requires_confirmation ? ' · needs review' : ''}
                                    </span>
                                  )}
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>

                  {needsProduct && (
                    <div className="stack-8">
                      <h3 className="subsection-title">Business fields used by the current processing pipeline</h3>
                      <p className="small muted">OptiStock pre-fills these fields when the complete column values support a clear meaning. Change only a suggestion that does not match your records; unknown fields remain preserved.</p>
                      <div className="grid-2">
                        {visibleFields.map((field) => {
                          const currentValue = plan.mapping?.[field] || '';
                          const options = profile.columns.map((column) => ({
                            value: column.column_id,
                            label: `${column.column_name} · ${column.inferred_type}`,
                            disabled: usedColumns.has(column.column_id) && currentValue !== column.column_id,
                          }));
                          return (
                            <SelectField
                              key={field}
                              label={FIELD_LABELS[field] || field}
                              value={currentValue}
                              onChange={(event) => updateFieldMapping(profile.upload_id, field, event.target.value)}
                              placeholder="Not mapped"
                              options={options}
                            />
                          );
                        })}
                      </div>
                    </div>
                  )}

                  {plan.role === 'sales_history' && (
                    <div className="grid-2">
                      {hasGenericSales && (
                        <SelectField
                          label="What does the generic sales value represent?"
                          value={plan.sales_measure || ''}
                          onChange={(event) => updatePlan(profile.upload_id, { sales_measure: event.target.value })}
                          placeholder="Choose units or revenue"
                          options={[
                            { value: 'units', label: 'Quantity / units sold' },
                            { value: 'revenue', label: 'Revenue / sales amount' },
                          ]}
                          required
                        />
                      )}
                      <SelectField
                        label="Date format"
                        value={plan.date_format || 'auto'}
                        onChange={(event) => updatePlan(profile.upload_id, { date_format: event.target.value })}
                        options={[
                          { value: 'auto', label: 'Automatic (only when unambiguous)' },
                          { value: 'day_first', label: 'Day first (DD/MM/YYYY)' },
                          { value: 'month_first', label: 'Month first (MM/DD/YYYY)' },
                        ]}
                      />
                    </div>
                  )}

                  {plan.role === 'orders' && (
                    <div style={{ maxWidth: 360 }}>
                      <SelectField
                        label="Order date format"
                        value={plan.date_format || 'auto'}
                        onChange={(event) => updatePlan(profile.upload_id, { date_format: event.target.value })}
                        options={[
                          { value: 'auto', label: 'Automatic (only when unambiguous)' },
                          { value: 'day_first', label: 'Day first (DD/MM/YYYY)' },
                          { value: 'month_first', label: 'Month first (MM/DD/YYYY)' },
                        ]}
                      />
                    </div>
                  )}

                  {plan.role === 'inventory' && plan.mapping?.transaction_date && (
                    <div style={{ maxWidth: 360 }}>
                      <SelectField
                        label="Inventory snapshot date format"
                        value={plan.date_format || 'auto'}
                        onChange={(event) => updatePlan(profile.upload_id, { date_format: event.target.value })}
                        options={[
                          { value: 'auto', label: 'Automatic (only when unambiguous)' },
                          { value: 'day_first', label: 'Day first (DD/MM/YYYY)' },
                          { value: 'month_first', label: 'Month first (MM/DD/YYYY)' },
                        ]}
                      />
                    </div>
                  )}

                  {needsStore && !selectedStore && (
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={!!plan.single_location_confirmed}
                        onChange={(event) => updatePlan(profile.upload_id, { single_location_confirmed: event.target.checked })}
                      />
                      <span>This file has no usable branch identifier. Confirm only if every row in this file belongs to one business location.</span>
                    </label>
                  )}

                  {needsStore && selectedStore && (
                    <p className="small muted">A store / branch identifier is mapped. Text branch codes are converted to stable internal location IDs while the original source values remain preserved.</p>
                  )}
                </article>
              );
            })}
          </section>

          {(discovery.relationships || []).length > 0 && (
            <section className="card stack-16" aria-labelledby="relationships-title">
              <h2 id="relationships-title" className="section-title">Possible relationships between files</h2>
              <p className="small muted">Evidence-backed candidates are approved by default to avoid repetitive manual clicks. You can reject any candidate. Approval only permits the backend to validate the exact keys and cardinality; unsafe or row-multiplying joins are still blocked.</p>
              {discovery.relationships.map((relationship, index) => (
                <div className="file-chip" key={`${relationship.left_file}-${relationship.right_file}-${index}`}>
                  <div className="stack-4" style={{ flex: 1 }}>
                    <strong>{relationship.left_file} · {relationship.left_column}</strong>
                    <span className="small muted">may match</span>
                    <strong>{relationship.right_file} · {relationship.right_column}</strong>
                    {relationship.join_columns?.length > 1 && (
                      <span className="small muted">Composite key: {relationship.join_columns.map((part) => `${part.left_column} ↔ ${part.right_column}`).join(' + ')}</span>
                    )}
                    {relationship.key_roles && (
                      <span className="small muted">Key evidence: left {relationship.key_roles.left?.replaceAll('_', ' ')} · right {relationship.key_roles.right?.replaceAll('_', ' ')}</span>
                    )}
                    <span className="small muted">{Math.round((relationship.distinct_value_overlap || 0) * 100)}% distinct-value overlap · {relationship.possible_cardinality || 'cardinality not determined'}</span>
                    <span className="small muted">{relationship.reason || relationship.evidence || 'Review key values, uniqueness and row coverage before approving.'}</span>
                    <label className="small" htmlFor={`relationship-${index}`}>Your decision</label>
                    <select id={`relationship-${index}`} className="input" value={relationshipDecisions[index] || 'approve'} onChange={(event) => setRelationshipDecisions((current) => ({ ...current, [index]: event.target.value }))}>
                      <option value="reject">Reject — do not join these files</option>
                      <option value="approve">Approve — allow validation and integration</option>
                    </select>
                  </div>
                </div>
              ))}
            </section>
          )}

          {pageError && <FormError message={pageError} />}

          <section className="card stack-12">
            <h2 className="section-title">
              <span className="step-num small-num">4</span>
              Confirm and process
            </h2>
            <p className="muted">OptiStock will validate the selected fields and create canonical business data only for supported file types. Reference and unknown files remain preserved and are not silently merged.</p>
            {hasHistory && (
              <label className="row gap-8 small" style={{ alignItems: 'flex-start' }}>
                <input type="checkbox" checked={appendHistory} onChange={(e) => setAppendHistory(e.target.checked)} disabled={busy} />
                <span>
                  <strong>Add to my existing sales history</strong> (history currently ends {date_max || 'at an earlier date'}).
                  Use this for newer sales: days from the new file&apos;s first date onward are replaced by the new data and earlier history is kept.
                  Leave unticked to replace the whole history with these files.
                </span>
              </label>
            )}
            <button type="button" className="btn btn-primary" onClick={confirmAndProcess} disabled={busy}>
              {busy ? 'Validating and processing...' : 'Confirm mappings and process data'}
            </button>

            {confirmation && (
              <div className="stack-8">
                <div className="banner banner-success">
                  <Icon name="check" />
                  <span>{confirmation.message}</span>
                </div>
                {confirmation.files?.map((file) => (
                  <div className="file-chip" key={file.upload_id}>
                    <span style={{ flex: 1 }}><strong>{file.file_name}</strong><span className="small muted"> · {file.role} · {file.status}</span></span>
                    <span className="small muted">{formatNumber(file.rows_accepted)} rows</span>
                  </div>
                ))}
              </div>
            )}

            {processing && (
              <div className="stack-8">
                <h3 className="subsection-title">Processing result</h3>
                <div className="kpi-grid">
                  <KpiCard label="Rows before aggregation" value={formatNumber(processing.rows_before_aggregation)} />
                  <KpiCard label="Rows after aggregation" value={formatNumber(processing.rows_after_aggregation)} />
                </div>
                <div className="banner banner-success">
                  <Icon name="check" />
                  <span>{processing.message}</span>
                </div>
                {processing.inventory_sync?.map((item, index) => (
                  <p className="small muted" key={`${item.source}-${index}`}>{item.source}: {item.message || `${item.synced ?? item.updated ?? 0} records processed.`}</p>
                ))}
              </div>
            )}

            {processing?.status === 'processed' && !processing?.processed_upload_id && (
              <div className="banner banner-warning">
                <Icon name="info" />
                <span>Your uploaded business data has been processed. Features requiring sales history, stock movements, cost or supplier delivery records will remain unavailable until those inputs exist.</span>
              </div>
            )}

            {canContinueToSalesWorkspace && (
              <div className="row space-between wrap gap-12">
                <p className="small muted">Your business data has passed mapping, relationship review and processing.</p>
                <button
                  type="button"
                  className="btn btn-primary btn-large"
                  onClick={handleContinueToDashboard}
                  disabled={busy}
                >
                  {busy ? 'Opening dashboard...' : 'Continue to dashboard'}
                  {!busy && <Icon name="right" />}
                </button>
              </div>
            )}
          </section>
        </>
      )}
      <UploadHistory refreshKey={processing?.processed_upload_id || ''} />
    </>
  );
}


/** Files this business has uploaded, newest first (Uploads and Data Management). */
function UploadHistory({ refreshKey }) {
  const [rows, setRows] = useState(null);
  useEffect(() => {
    let active = true;
    api.getUploads().then((data) => active && setRows(Array.isArray(data) ? data : [])).catch(() => active && setRows([]));
    return () => { active = false; };
  }, [refreshKey]);
  if (!rows || rows.length === 0) return null;
  return (
    <section className="card stack-12">
      <h2 className="section-title">Upload history</h2>
      <div className="table-wrap">
        <table className="table">
          <caption className="sr-only">Uploaded and processed files</caption>
          <thead>
            <tr>
              <th scope="col">Uploaded</th>
              <th scope="col">File</th>
              <th scope="col">Detected as</th>
              <th scope="col">Status</th>
              <th scope="col" className="num">Rows accepted</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, 30).map((row) => (
              <tr key={row.upload_id}>
                <td className="small">{new Date(row.created_at).toLocaleString()}</td>
                <td>{row.file_name}{row.is_active_sales_history ? <span className="badge status-approved" style={{ marginLeft: 8 }}>In use</span> : null}</td>
                <td className="small">{(row.file_role || 'unknown').replaceAll('_', ' ')}</td>
                <td className="small">{row.status}</td>
                <td className="num">{formatNumber(row.rows_accepted)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
