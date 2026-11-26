BEGIN;

-- Mapping tables can be prefilled during upload with anonymized IDs set to NULL
-- Later, when anonymization finishes, update the anon_id fields

-- orthanc_id = identifier from Orthanc database (patient_id, study_id, series_id, instance_id)
-- dicom_id = identifier from DICOM tags (PatientID, StudyInstanceUID, SeriesInstanceUID, SOPInstanceUID)

-- Patient mapping
-- The patient-level identifiers are not guaranteed to be globally unique, and might collide between different hospitals
-- So, it is recomended to do queries at least at the study level
CREATE TABLE IF NOT EXISTS patient (
    db_patient_id BIGSERIAL PRIMARY KEY,
    -- "patient_id" from Orthanc
    original_orthanc_patient_id TEXT NOT NULL UNIQUE,
    anonymized_orthanc_patient_id TEXT UNIQUE,
    -- "PatientID" from DICOM tags (0010,0020)
    original_dicom_patient_id TEXT NOT NULL UNIQUE,
    anonymized_dicom_patient_id TEXT UNIQUE,
    -- Timestamps
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    anonymized_at TIMESTAMPTZ
);

-- Study mapping
CREATE TABLE IF NOT EXISTS study (
    db_study_id BIGSERIAL PRIMARY KEY,
    -- Foreign key to patients table
    db_patient_id BIGINT NOT NULL REFERENCES patient(db_patient_id) ON DELETE RESTRICT,
    -- "study_id" from Orthanc
    original_orthanc_study_id TEXT NOT NULL UNIQUE,
    anonymized_orthanc_study_id TEXT UNIQUE,
    -- "StudyInstanceUID" from DICOM tags (0020,000D)
    original_dicom_study_id TEXT NOT NULL UNIQUE,
    anonymized_dicom_study_id TEXT UNIQUE,
    -- Timestamps
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    anonymized_at TIMESTAMPTZ
);

-- Series mapping
CREATE TABLE IF NOT EXISTS series (
    db_series_id BIGSERIAL PRIMARY KEY,
    -- Foreign key to studies table
    db_study_id BIGINT NOT NULL REFERENCES study(db_study_id) ON DELETE RESTRICT,
    -- "series_id" from Orthanc
    original_orthanc_series_id TEXT NOT NULL UNIQUE,
    anonymized_orthanc_series_id TEXT UNIQUE,
    -- "SeriesInstanceUID" from DICOM tags (0020,000E)
    original_dicom_series_id TEXT NOT NULL UNIQUE,
    anonymized_dicom_series_id TEXT UNIQUE,
    -- Timestamps
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    anonymized_at TIMESTAMPTZ
);

-- Instance mapping
CREATE TABLE IF NOT EXISTS instance (
    db_instance_id BIGSERIAL PRIMARY KEY,
    -- Foreign key to series table
    db_series_id BIGINT NOT NULL REFERENCES series(db_series_id) ON DELETE RESTRICT,
    -- "instance_id" from Orthanc
    original_orthanc_instance_id TEXT NOT NULL UNIQUE,
    anonymized_orthanc_instance_id TEXT UNIQUE,
    -- "SOPInstanceUID" from DICOM tags (0008,0018)
    original_dicom_instance_id TEXT NOT NULL UNIQUE,
    anonymized_dicom_instance_id TEXT UNIQUE,
    -- DICOM paths aquired during upload (sources)
    -- The ideia is to keep track of all the file paths that were used to upload the same instance
    upload_paths JSONB NOT NULL DEFAULT '[]'::jsonb,
    -- Timestamps
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    anonymized_at TIMESTAMPTZ,
    -- Ensure upload_paths is always a JSON array
    CHECK (jsonb_typeof(upload_paths) = 'array')
);

-- Query metadata table linked to studies
CREATE TABLE IF NOT EXISTS study_metadata (
    -- Foreign key to study
    db_study_id BIGINT PRIMARY KEY REFERENCES study(db_study_id) ON DELETE CASCADE,
    -- Origin of the data (e.g., researcher name, doctor name, etc.)
    data_origin TEXT NOT NULL DEFAULT 'unknown',
    -- Free-form JSONB field for any additional metadata attributes
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    -- Timestamps
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- Ensure attributes is always a JSON object
    CHECK (jsonb_typeof(attributes) = 'object')
);

-- Indexes for efficient querying
CREATE INDEX IF NOT EXISTS idx_study_metadata_data_origin
    ON study_metadata (data_origin);

-- GIN index for efficient querying of JSONB attributes
CREATE INDEX IF NOT EXISTS idx_study_metadata_attributes_gin
    ON study_metadata USING GIN (attributes);

COMMIT;