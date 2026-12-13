
import { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import PageHeader from '../components/PageHeader.jsx';
import { SelectField, FormError } from '../components/Fields.jsx';
import KpiCard from '../components/KpiCard.jsx';
import Icon from '../components/Icon.jsx';
import * as api from '../api/endpoints.js';
import { useAppData } from '../context/AppDataContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import {
  errorMessage,
  fieldErrors,
  ApiError,
} from '../api/client.js';
import { MAX_UPLOAD_MB } from '../config.js';
import {
  validateUploadFile,
  inspectCsv,
} from '../utils/validation.js';
import {
  formatBytes,
  formatDate,
  formatNumber,
} from '../utils/format.js';

const ALIASES = {
  date: [
    'date', 'sale_date', 'sales_date', 'transaction_date',
    'order_date', 'invoice_date', 'timestamp', 'created_at',
  ],
  store_nbr: [
    'store_nbr',
    'store',
    'store_id',
    'shop_id',
    'branch_id', 'branch', 'location_id', 'outlet_id',
  ],
  family: [
    'family',
    'product',
    'product_name',
    'item',
    'item_name',
    'category',
    'sku', 'product_id', 'product_description', 'item_id',
    'stock_code', 'description',
  ],
  sales: [
    'sales',
    'quantity',
    'qty',
    'units_sold',
    'quantity_sold',
    'sales_quantity', 'sold_quantity', 'number_of_units',
    'revenue', 'sales_amount', 'sales_value', 'total_sales',
  ],
  onpromotion: [
    'onpromotion',
    'promotion',
    'discount', 'discount_percentage', 'promotion_flag',
    'is_promoted', 'on_promotion',
  ],
  current_price: [
    'current_price',
    'selling_price',
    'price',
    'unit_price', 'retail_price', 'sale_price',
  ],
  unit_cost: [
    'unit_cost',
    'purchase_price',
    'cost',
    'cost_price', 'buying_price', 'unit_purchase_cost',
  ],
  current_stock: [
    'current_stock',
    'stock',
    'stock_quantity',
    'inventory',
    'available_stock', 'closing_stock', 'on_hand',
    'quantity_on_hand',
  ],
  lead_time_days: [
    'lead_time_days',
    'lead_time', 'delivery_days', 'supplier_lead_time',
  ],
  pack_size: [
    'pack_size',
    'package_size', 'units_per_pack', 'items_per_pack',
  ],
  supplier_name: [
    'supplier_name',
    'supplier',
    'vendor', 'vendor_name',
  ],
};

const ROLE_LABELS = {
  sales_history: 'Sales history',
  transactions: 'Transactions',
  holiday_calendar: 'Holiday calendar',
  oil_prices: 'Oil prices',
  store_info: 'Store information',
  inventory: 'Inventory',
  pricing: 'Pricing',
  unknown: 'Needs review',
};

const FIELD_LABELS = {
  date: 'Date', store_nbr: 'Store / branch', family: 'Product / item',
  sales: 'Sales / quantity / revenue', onpromotion: 'Promotion / discount',
  current_price: 'Selling price', unit_cost: 'Unit cost',
  current_stock: 'Current stock', lead_time_days: 'Lead time',
  pack_size: 'Pack size', supplier_name: 'Supplier',
};

function matchingColumn(detected, aliases) {
  const normalized = (value) => String(value).trim().toLowerCase().replace(/[^a-z0-9]/g, '');
  const wanted = new Set(aliases.map(normalized));
  return detected.find((column) => wanted.has(normalized(column))) || null;
}

function availableFields(detected) {
  return Object.keys(ALIASES).filter((field) =>
    matchingColumn(detected, ALIASES[field])
  );
}

function makeInitialMapping(detected) {
  const next = {};
  for (const field of availableFields(detected)) {
    next[field] = matchingColumn(detected, ALIASES[field]);
  }
  return next;
}

function validateDynamicMapping(mapping) {
  const errors = {};
  if (!mapping.date) errors.date = 'A date column is required for forecasting.';
  if (!mapping.family) errors.family = 'A product or item identifier is required.';
  if (!mapping.sales) errors.sales = 'A sales, quantity, or revenue column is required.';
  return errors;
}

export default function UploadPage() {
  const { markets, market, setSelectedCity } = useAppData();
  const toast = useToast();
  const navigate = useNavigate();

  const inputRef = useRef(null);
  const folderRef = useRef(null);

  const [country, setCountry] = useState(
    market?.country_code || ''
  );
  const [city, setCity] = useState('');

  const [files, setFiles] = useState([]);
  const [selectionMode, setSelectionMode] = useState('files');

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

  const [salesMeasure, setSalesMeasure] = useState('');
  const [singleLocationConfirmed, setSingleLocationConfirmed] =
    useState(false);

  const [confirming, setConfirming] = useState(false);
  const [lateConfirmed, setLateConfirmed] = useState(false);

  // Folder / multi-file dataset state.
  const [datasetId, setDatasetId] = useState(null);
  const [datasetFiles, setDatasetFiles] = useState([]);
  const [datasetResult, setDatasetResult] = useState(null);
  const [datasetReady, setDatasetReady] = useState(false);
  const [datasetBusy, setDatasetBusy] = useState(false);

  const cities =
    markets.find((item) => item.country_code === country)?.cities || [];

  const uploading = progress !== null;
  const currentFile = files[0]?.file || null;

  const useFolderWorkflow =
    selectionMode === 'folder' || files.length > 1;

  // ------------------------------------------------
  // RESET WORKFLOW
  // ------------------------------------------------

  const resetWorkflow = () => {
    setFiles([]);
    setSelectionMode('files');

    setSalesMeasure('');
    setSingleLocationConfirmed(false);

    setColumns([]);
    setFileError(null);
    setUploadError(null);
    setReport(null);

    setMapping({});
    setMappingErrors({});
    setMappingStatus(null);

    setProgress(null);
    setLateConfirmed(false);

    setDatasetId(null);
    setDatasetFiles([]);
    setDatasetResult(null);
    setDatasetReady(false);
    setDatasetBusy(false);
  };

  // ------------------------------------------------
  // FILE SELECTION
  // ------------------------------------------------

  const prepareFiles = async (fileList, mode = 'files') => {
    resetWorkflow();

    const selected = Array.from(fileList || []).filter(
      (file) =>
        !file.name.startsWith('.') &&
        !file.name.startsWith('~$')
    );

    if (!selected.length) {
      setFileError('Please choose at least one data file.');
      return;
    }

    const prepared = [];

    for (const file of selected) {
      const error = validateUploadFile(file, MAX_UPLOAD_MB);

      if (error) {
        setFileError(`${file.name}: ${error}`);
        return;
      }

      try {
        const info = await inspectCsv(file);

        if (info.error) {
          setFileError(`${file.name}: ${info.error}`);
          return;
        }

        prepared.push({
          file,
          columns: info.columns || [],
        });
      } catch (error) {
        console.error('File inspection failed:', error);

        setFileError(
          `Could not inspect ${file.name}. Please check its contents.`
        );

        return;
      }
    }

    setFiles(prepared);
    setSelectionMode(mode);

    toast.success(
      `${prepared.length} file${prepared.length === 1 ? '' : 's'} selected.`
    );
  };

  const onDrop = (event) => {
    event.preventDefault();
    setDragOver(false);

    const dropped = event.dataTransfer?.files;

    if (dropped?.length) {
      prepareFiles(dropped, 'files');
    }
  };

  // ------------------------------------------------
  // MARKET VALIDATION
  // ------------------------------------------------

  const validateMarket = () => {
    const errors = {};

    if (!country) {
      errors.country_code = 'Please choose a country.';
    }

    if (city && !cities.includes(city)) {
      errors.city =
        'Please choose a city in the selected country.';
    }

    setMarketErrors(errors);

    return Object.keys(errors).length === 0;
  };

  // ------------------------------------------------
  // SINGLE-FILE UPLOAD
  // ------------------------------------------------

  const uploadSingleFile = async () => {
    const item = files[0];

    if (!item) {
      setFileError('No file is selected for upload.');
      return;
    }

    setReport(null);
    setColumns([]);
    setMapping({});
    setMappingErrors({});
    setMappingStatus(null);

    setSalesMeasure('');
    setSingleLocationConfirmed(false);

    setUploadError(null);
    setLateConfirmed(false);
    setDatasetReady(false);
    setDatasetResult(null);

    setProgress(0);

    try {
      const res = await api.uploadFile(
        {
          file: item.file,
          country_code: country,
          city,
        },
        setProgress
      );

      if (!res?.upload_id) {
        throw new Error(
          'The server did not return an upload ID.'
        );
      }

      if (!res?.dataset_id) {
        throw new Error(
          'Upload response did not include a dataset ID.'
        );
      }

      setDatasetId(res.dataset_id);

      const detected = Array.isArray(res.columns_detected)
        ? res.columns_detected
        : [];

      const availableColumns =
        detected.length > 0 ? detected : item.columns;

      if (!availableColumns.length) {
        throw new Error(
          `No columns were detected in ${item.file.name}.`
        );
      }

      setColumns(availableColumns);
      setReport(res);
      setMapping(makeInitialMapping(availableColumns));
      setSelectedCity(city);
    } catch (error) {
      setMarketErrors(fieldErrors(error));

      if (
        error instanceof ApiError &&
        (error.status === 413 || error.status === 415)
      ) {
        setFileError(errorMessage(error));
      } else {
        setUploadError(error);
      }
    } finally {
      setProgress(null);
    }
  };

  // ------------------------------------------------
  // SINGLE-FILE MAPPING AND PROCESSING
  // ------------------------------------------------

  const confirmSingleFileMapping = async () => {
    const errors = validateDynamicMapping(mapping);

    setMappingErrors(errors);

    if (
      Object.keys(errors).length ||
      confirming ||
      !report?.upload_id
    ) {
      return;
    }

    if (!salesMeasure) {
      toast.error(
        'Please specify whether sales means units or revenue.'
      );
      return;
    }

    if (
      !mapping.store_nbr &&
      !singleLocationConfirmed
    ) {
      toast.error(
        'Please confirm that your business has only one location.'
      );
      return;
    }

    if (!datasetId) {
      toast.error(
        'Dataset ID is missing. Please upload the file again.'
      );
      return;
    }

    setConfirming(true);
    setDatasetReady(false);
    setDatasetResult(null);

    try {
      const result = await api.confirmMapping({
        upload_id: report.upload_id,
        mapping,
        sales_measure: salesMeasure,
        single_location_confirmed: singleLocationConfirmed,
      });

      setMappingStatus(result?.status || null);

      if (result?.status === 'needs_fix') {
        const fieldErrorMap = {};

        for (const error of result.errors || []) {
          if (error?.field && !fieldErrorMap[error.field]) {
            fieldErrorMap[error.field] = error.message;
          }
        }

        setMappingErrors(fieldErrorMap);

        toast.error('Some columns need correction.');
        return;
      }

      if (result?.status !== 'ready') {
        toast.error(
          'The server has not marked this file as ready.'
        );
        return;
      }

      const processed = await api.processDataset(datasetId);

      if (processed?.status !== 'processed') {
        throw new Error(
          processed?.message ||
          'Dataset processing could not be completed.'
        );
      }

      setDatasetResult(processed);
      setDatasetReady(true);
      setSelectedCity(city);

      toast.success(
        'Mapping confirmed and dataset processing completed!'
      );
    } catch (error) {
      setMappingErrors(fieldErrors(error));
      toast.error(errorMessage(error));
    } finally {
      setConfirming(false);
    }
  };

  // ------------------------------------------------
  // FOLDER / MULTI-FILE WORKFLOW
  // ------------------------------------------------

  const uploadAndProcessDataset = async () => {
    setDatasetBusy(true);
    setUploadError(null);
    setDatasetReady(false);
    setDatasetResult(null);
    setDatasetFiles([]);

    let currentStep = 'Starting folder upload';

    try {
      const uploaded = await api.uploadFolder({
        files: files.map((item) => item.file),
        country_code: country,
        city,
      });

      if (!uploaded?.dataset_id) {
        throw new Error('No dataset ID returned.');
      }

      const id = uploaded.dataset_id;
      setDatasetId(id);

      currentStep = 'Reviewing uploaded dataset';

      const reviewed = await api.reviewDataset(id);

      if (
        !Array.isArray(reviewed?.files) ||
        !reviewed.files.length
      ) {
        throw new Error('No uploaded files found.');
      }

      setDatasetFiles(reviewed.files);

      currentStep = 'Mapping dataset files';

      const mapped = await api.mapDatasetFiles(id);

      const mappingResults = Array.isArray(mapped?.files)
        ? mapped.files
        : [];

      const mergedFiles = reviewed.files.map((file) => ({
        ...file,
        ...(mappingResults.find(
          (item) => item.file_name === file.file_name
        ) || {}),
      }));

      setDatasetFiles(mergedFiles);

      const hasUsableSales = !!mapped?.sales_history_found;
      const hasUsableInventoryOrPricing = mappingResults.some((file) =>
        ['inventory', 'pricing'].includes(file.file_role) && file.status === 'ready'
      );

      if (!hasUsableSales && !hasUsableInventoryOrPricing) {
        throw new Error(
          'OptiStock could not identify usable sales, inventory, or pricing data in this folder. Check the detected columns for each file.'
        );
      }

      // Unrelated or unsupported files do not prevent valid files from being processed.
      currentStep = hasUsableSales
        ? 'Processing sales and supporting data'
        : 'Processing inventory and pricing data';

      const processed = await api.processDataset(id);

      if (processed?.status !== 'processed') {
        throw new Error(
          processed?.message || 'Processing failed.'
        );
      }

      setDatasetResult(processed);
      setDatasetReady(true);
      setSelectedCity(city);

      toast.success(processed?.rows_after_aggregation ? 'Dataset processed successfully.' : 'Inventory/pricing data processed successfully.');
    } catch (error) {
      console.error('FAILED AT:', currentStep);
      console.error('ERROR DETAILS:', error);

      setUploadError(
        new Error(
          `${currentStep}: ${errorMessage(error)}`
        )
      );

      toast.error(
        `${currentStep}: ${errorMessage(error)}`
      );
    } finally {
      setDatasetBusy(false);
    }
  };

  // ------------------------------------------------
  // START UPLOAD
  // ------------------------------------------------

  const startUpload = async () => {
    if (!validateMarket()) {
      return;
    }

    if (!files.length || uploading || confirming || datasetBusy) {
      return;
    }

    setReport(null);
    setUploadError(null);
    setDatasetId(null);
    setDatasetFiles([]);
    setDatasetResult(null);
    setDatasetReady(false);

    if (useFolderWorkflow) {
      await uploadAndProcessDataset();
    } else {
      await uploadSingleFile();
    }
  };

  // ------------------------------------------------
  // UPDATE COLUMN MAPPING
  // ------------------------------------------------

  const setMap = (field, column) => {
    setMapping((previous) => ({
      ...previous,
      [field]: column || null,
    }));

    setMappingErrors({});
    setMappingStatus(null);
    setDatasetReady(false);
    setDatasetResult(null);

    if (field === 'store_nbr') {
      setSingleLocationConfirmed(false);
    }
  };

  // ------------------------------------------------
  // DISPLAY VALUES
  // ------------------------------------------------

  const late = Array.isArray(report?.late_opening_stores)
    ? report.late_opening_stores
    : [];

  const hasLateWarning =
    (report?.warnings || []).some(
      (warning) => warning.code === 'LATE_OPENING'
    ) || late.length > 0;

  const mappingValid =
    !!report &&
    Object.keys(validateDynamicMapping(mapping)).length === 0;

  const canContinueSingle =
    datasetReady &&
    (!hasLateWarning || lateConfirmed);

  const usedColumns = new Set(
    Object.values(mapping).filter(Boolean)
  );

  const canContinue = useFolderWorkflow
    ? datasetReady
    : canContinueSingle;

  // ------------------------------------------------
  // PAGE UI
  // ------------------------------------------------

  return (
    <>
      <PageHeader
        title="Upload and setup"
        description="Bring in your business data. We will identify the files and validate the information before forecasting."
      />

      {/* --------------------------------------------
          STEP 1: MARKET AND FILES
      --------------------------------------------- */}

      <section className="card stack-16" aria-labelledby="step1">
        <h2 id="step1" className="section-title">
          <span className="step-num small-num">1</span>
          Market and files
        </h2>

        <div className="grid-2">
          <SelectField
            label="Country"
            value={country}
            onChange={(event) => {
              setCountry(event.target.value);
              setCity('');
              setMarketErrors({});
              resetWorkflow();
            }}
            placeholder="Choose a country"
            options={markets.map((item) => ({
              value: item.country_code,
              label: item.country_name,
            }))}
            error={marketErrors.country_code}
            required
          />

          <SelectField
            label="City"
            value={city}
            onChange={(event) => {
              setCity(event.target.value);
              setMarketErrors({});
            }}
            disabled={!country}
            placeholder={
              country
                ? 'Choose a city (optional)'
                : 'Choose a country first'
            }
            options={cities.map((item) => ({
              value: item,
              label: item,
            }))}
            error={marketErrors.city}
          />
        </div>

        <div
          className={`dropzone ${dragOver ? 'is-over' : ''} ${
            fileError ? 'has-error' : ''
          }`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={onDrop}
        >
          <Icon name="upload" size={28} />

          <p>
            <strong>Drag and drop your data files here</strong>
          </p>

          <div className="row gap-12 wrap">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => inputRef.current?.click()}
              disabled={uploading || confirming || datasetBusy}
            >
              Choose files
            </button>

            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => folderRef.current?.click()}
              disabled={uploading || confirming || datasetBusy}
            >
              Choose folder
            </button>
          </div>

          <input
            ref={inputRef}
            type="file"
            accept=".csv,.xlsx,.xls,.json,.tsv"
            multiple
            className="sr-only"
            tabIndex={-1}
            aria-label="Choose data files"
            onChange={(event) => {
              if (event.target.files?.length) {
                prepareFiles(event.target.files, 'files');
              }

              event.target.value = '';
            }}
          />

          <input
            ref={folderRef}
            type="file"
            accept=".csv,.xlsx,.xls,.json,.tsv"
            webkitdirectory=""
            directory=""
            multiple
            className="sr-only"
            tabIndex={-1}
            aria-label="Choose a folder containing data files"
            onChange={(event) => {
              if (event.target.files?.length) {
                prepareFiles(event.target.files, 'folder');
              }

              event.target.value = '';
            }}
          />

          <p className="small muted">
            Supported formats: CSV, XLSX, XLS, JSON and TSV.
          </p>

          <p className="small muted">
            Each file must be within {MAX_UPLOAD_MB} MB.
            Country is required; city is optional.
          </p>

          <p className="small muted">
            For multiple files, OptiStock identifies their roles
            separately. Only sales-history files are processed
            together for forecasting.
          </p>
        </div>

        {fileError && (
          <p className="field-error" role="alert">
            {fileError}
          </p>
        )}

        {files.length > 0 && (
          <div className="stack-8">
            <div className="row space-between wrap gap-8">
              <strong>
                {files.length} file{files.length === 1 ? '' : 's'} selected
              </strong>

              <button
                type="button"
                className="btn btn-ghost"
                onClick={resetWorkflow}
                disabled={uploading || confirming || datasetBusy}
              >
                Remove selection
              </button>
            </div>

            <ul className="stack-8">
              {files.map((item, index) => (
                <li
                  key={`${item.file.name}-${index}`}
                  className="file-chip"
                >
                  <Icon name="file" />

                  <span className="file-name">
                    {item.file.webkitRelativePath || item.file.name}
                  </span>

                  <span className="muted small">
                    {formatBytes(item.file.size)}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {uploading && (
          <div
            className="progress"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={progress ?? 0}
            aria-label="Upload progress"
          >
            <div
              className="progress-bar"
              style={{ width: `${progress ?? 0}%` }}
            />

            <span className="small">
              {useFolderWorkflow
                ? 'Uploading dataset...'
                : `Uploading ${currentFile?.name || 'file'}...`}
            </span>
          </div>
        )}

        {uploadError && (
          <FormError message={errorMessage(uploadError)} />
        )}

        <div>
          <button
            type="button"
            className="btn btn-primary"
            onClick={startUpload}
            disabled={
              !files.length ||
              !country ||
              uploading ||
              confirming ||
              datasetBusy ||
              (!useFolderWorkflow && !!report)
            }
          >
            {datasetBusy
              ? 'Processing dataset...'
              : useFolderWorkflow
              ? 'Upload and process dataset'
              : 'Upload and check'}
          </button>
        </div>
      </section>

      {/* --------------------------------------------
          FOLDER / MULTI-FILE RESULTS
      --------------------------------------------- */}

      {useFolderWorkflow && datasetFiles.length > 0 && (
        <section
          className="card stack-16"
          aria-labelledby="dataset-review"
        >
          <h2 id="dataset-review" className="section-title">
            <span className="step-num small-num">2</span>
            Dataset file detection
          </h2>

          <p className="muted">
            OptiStock has examined the uploaded files and identified
            their likely purpose.
          </p>

          <div className="stack-8">
            {datasetFiles.map((file, index) => (
              <div
                className="file-chip"
                key={file.upload_id || `${file.file_name}-${index}`}
              >
                <Icon name="file" />

                <div className="stack-4" style={{ flex: 1 }}>
                  <strong>{file.file_name}</strong>

                  <span className="small muted">
                    {ROLE_LABELS[file.file_role] ||
                      file.file_role ||
                      'Unknown'}
                    {' · '}
                    {file.rows_accepted != null
                      ? `${formatNumber(file.rows_accepted)} accepted rows`
                      : `${formatNumber(file.rows)} source rows`}
                  </span>

                  {file.message && (
                    <span className="small muted">
                      {file.message}
                    </span>
                  )}
                  {Array.isArray(file.detected_columns) && file.detected_columns.length > 0 && (
                    <span className="small muted">Columns found: {file.detected_columns.join(' · ')}</span>
                  )}
                </div>

                {file.status === 'ready' ? (
                  <span className="text-low small">
                    <Icon name="check" /> Ready
                  </span>
                ) : (
                  <span className="text-high small">
                    <Icon name="alert" /> Review
                  </span>
                )}
              </div>
            ))}
          </div>

          {datasetResult && (
            <div className="stack-16">
              <h3 className="subsection-title">
                Processing result
              </h3>

              {datasetReady ? (
                <>
                  <div className="kpi-grid">
                    <KpiCard
                      label="Rows before aggregation"
                      value={formatNumber(
                        datasetResult.rows_before_aggregation
                      )}
                    />

                    <KpiCard
                      label="Rows after aggregation"
                      value={formatNumber(
                        datasetResult.rows_after_aggregation
                      )}
                    />
                  </div>

                  <div className="banner banner-success">
                    <Icon name="check" />
                    <span>
                      <strong>
                        Sales history processed successfully.
                      </strong>
                      {' '}
                      {datasetResult.message}
                    </span>
                  </div>

                  <p className="small muted">
                    Supporting files are kept separate. They have
                    not been merged into sales history.
                  </p>
                </>
              ) : (
                <div className="banner banner-warning">
                  <Icon name="alert" />
                  <span>{datasetResult.message}</span>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {/* --------------------------------------------
          SINGLE-FILE PREVIEW
      --------------------------------------------- */}

      {!useFolderWorkflow && report && (
        <>
          <section
            className="card stack-16"
            aria-labelledby="step2"
          >
            <h2 id="step2" className="section-title">
              <span className="step-num small-num">2</span>
              What we found
            </h2>

            <p className="muted">
              {report.file_name || currentFile?.name}
            </p>

            <div className="kpi-grid">
              <KpiCard
                label="Rows"
                value={formatNumber(report.rows)}
              />

              <KpiCard
                label="Date range"
                value={
                  <span className="kpi-value-small">
                    {formatDate(report.date_min)}
                    {' – '}
                    {formatDate(report.date_max)}
                  </span>
                }
              />

              <KpiCard
                label="Stores"
                value={formatNumber(report.stores_count)}
              />

              <KpiCard
                label="Product families"
                value={formatNumber(report.families_count)}
              />

              <KpiCard
                label="Missing values"
                value={formatNumber(report.missing_values)}
              />
            </div>

            {(report.warnings || []).length > 0 && (
              <div>
                <h3 className="subsection-title">Warnings</h3>

                <ul className="warning-list">
                  {report.warnings.map((warning, index) => (
                    <li
                      key={`${warning.code}-${index}`}
                      className="banner banner-warning"
                    >
                      <Icon name="alert" />

                      <span>
                        <strong>{warning.code}</strong>

                        {warning.store_nbr != null && (
                          <span className="muted">
                            {' '}· Store {warning.store_nbr} ·{' '}
                          </span>
                        )}

                        {warning.message}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {hasLateWarning && late.length > 0 && (
              <div className="late-box">
                <h3 className="subsection-title">
                  Stores that opened late
                </h3>

                <p className="muted small">
                  These stores have no sales before the date shown.
                  We will only use data from that date onward.
                </p>

                <table className="table table-compact">
                  <thead>
                    <tr>
                      <th scope="col">Store</th>
                      <th scope="col">First sale</th>
                    </tr>
                  </thead>

                  <tbody>
                    {late.map((store) => (
                      <tr key={store.store_nbr}>
                        <td>Store {store.store_nbr}</td>
                        <td>
                          {formatDate(store.first_sale_date)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>

                <label className="checkbox">
                  <input
                    type="checkbox"
                    checked={lateConfirmed}
                    onChange={(event) =>
                      setLateConfirmed(event.target.checked)
                    }
                  />

                  <span>
                    Yes, these stores opened on these dates.
                  </span>
                </label>
              </div>
            )}
          </section>

          {/* --------------------------------------------
              SINGLE-FILE COLUMN MAPPING
          --------------------------------------------- */}

          <section
            className="card stack-16"
            aria-labelledby="step3"
          >
            <h2 id="step3" className="section-title">
              <span className="step-num small-num">3</span>
              Match columns
            </h2>

            <p className="muted">
              Match the columns in your file. Each column can
              be used only once.
            </p>

            {/* Sales meaning */}
            <div className="stack-8">
              <label htmlFor="sales-measure">
                What does your sales column represent?
              </label>

              <select
                id="sales-measure"
                className="input"
                value={salesMeasure}
                onChange={(event) => {
                  setSalesMeasure(event.target.value);
                  setMappingStatus(null);
                  setDatasetReady(false);
                  setDatasetResult(null);
                }}
              >
                <option value="">Choose sales meaning</option>
                <option value="units">
                  Quantity / units sold
                </option>
                <option value="revenue">
                  Revenue / sales amount
                </option>
              </select>

              <p className="small muted">
                Choose units if the column contains quantities sold.
                Choose revenue if it contains monetary sales amounts.
              </p>
            </div>

            <div className="mapping-grid">
              {availableFields(columns).map((field) => {
                const required = ['date', 'family', 'sales'].includes(field);
                return (
                  <SelectField
                    key={field}
                    label={FIELD_LABELS[field] || field}
                    value={mapping[field] || ''}
                    onChange={(event) => setMap(field, event.target.value)}
                    placeholder="Choose detected column"
                    options={columns.map((column) => ({
                      value: column, label: column,
                      disabled: usedColumns.has(column) && mapping[field] !== column,
                    }))}
                    error={mappingErrors[field]}
                    required={required}
                  />
                );
              })}
            </div>

            {/* Single-location confirmation */}
            {!mapping.store_nbr && (
              <div className="stack-8">
                <label className="checkbox">
                  <input
                    type="checkbox"
                    checked={singleLocationConfirmed}
                    onChange={(event) => {
                      setSingleLocationConfirmed(
                        event.target.checked
                      );
                      setMappingStatus(null);
                      setDatasetReady(false);
                      setDatasetResult(null);
                    }}
                  />

                  <span>
                    My business has only one location, and this file
                    contains sales for that location.
                  </span>
                </label>

                {!singleLocationConfirmed && (
                  <p className="small text-high">
                    Please confirm this before continuing without
                    a store or branch column.
                  </p>
                )}
              </div>
            )}

            <div className="row gap-12 wrap">
              <button
                type="button"
                className="btn btn-secondary"
                onClick={confirmSingleFileMapping}
                disabled={
                  confirming ||
                  !mappingValid ||
                  mappingStatus === 'ready'
                }
              >
                {confirming
                  ? 'Checking...'
                  : mappingStatus === 'ready'
                  ? 'Mapping confirmed'
                  : 'Confirm mapping'}
              </button>

              {mappingStatus === 'ready' && (
                <span className="text-low row gap-4">
                  <Icon name="check" /> Ready
                </span>
              )}

              {mappingStatus === 'needs_fix' && (
                <span
                  className="text-high row gap-4"
                  role="alert"
                >
                  <Icon name="alert" /> Some fields need fixing
                </span>
              )}
            </div>
          </section>
        </>
      )}

      {/* --------------------------------------------
          SINGLE-FILE PROCESSING RESULT
      --------------------------------------------- */}

      {!useFolderWorkflow && datasetReady && datasetResult && (
        <section className="card stack-16">
          <h2 className="section-title">
            <span className="step-num small-num">4</span>
            Dataset processing result
          </h2>

          <div className="kpi-grid">
            <KpiCard
              label="Rows before aggregation"
              value={formatNumber(
                datasetResult.rows_before_aggregation
              )}
            />

            <KpiCard
              label="Rows after aggregation"
              value={formatNumber(
                datasetResult.rows_after_aggregation
              )}
            />
          </div>

          <div className="banner banner-success">
            <Icon name="check" />
            <span>
              <strong>
                Sales history processed successfully.
              </strong>
              {' '}
              {datasetResult.message}
            </span>
          </div>
        </section>
      )}

      {/* --------------------------------------------
          CONTINUE TO DASHBOARD
      --------------------------------------------- */}

      {datasetReady && (
        <div className="row space-between wrap gap-12">
          <p className="muted small">
            Your sales-history dataset has been processed.
          </p>

          <button
            type="button"
            className="btn btn-primary btn-large"
            disabled={!canContinue || datasetBusy}
            onClick={() => navigate('/')}
          >
            Continue to dashboard <Icon name="right" />
          </button>
        </div>
      )}
    </>
  );
}
