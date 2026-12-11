# MICPACS

**A Research PACS for Medical Imaging**

MICPACS is a research-oriented platform for managing DICOM imaging data and supporting reproducible research workflows. Built on Orthanc and deployed with Docker, it extends a conventional PACS setup with tools for research data management and processing. The main capabilities include:

- Separate repositories for original and anonymized studies, with automated ingestion and de-identification.
- PostgreSQL storage for identifier mappings and research-specific metadata.
- REST APIs and scripts for querying and retrieving studies, as well as tasks such as control-cohort matching.

The platform is designed to make PACS capabilities practical for research teams.

## Architecture

The deployment includes an **Origin PACS** for original studies and an **Anonymized PACS** for de-identified studies. PostgreSQL provides persistence for the Orthanc indexes and the MICPACS metadata database. Nginx exposes the services through a single entry point, and pgAdmin provides a web interface for database administration.

The main services and their relationships are shown below.

![micpacs-structure](images/micpacs-structure.png)

## MICPACS Database

The MICPACS database complements Orthanc's DICOM index by storing mappings between original and anonymized identifiers, along with research metadata that may not belong in DICOM files. This metadata supports project-level organization and traceability.

![micpacs-db](images/micpacs-db-small.png)

## Run MICPACS with Docker

1. Create a `.env` file in the project root with your credentials. Example:

    ```bash
    VERBOSE=False
    ORTHANC_ADMIN_USERNAME=admin
    ORTHANC_ADMIN_PASSWORD=admin
    ORTHANC_READONLY_USERNAME=orthanc
    ORTHANC_READONLY_PASSWORD=orthanc
    ANONYMIZATION_SECRET_KEY=secret_key

    POSTGRES_DB=postgres
    POSTGRES_ADMIN_USERNAME=admin
    POSTGRES_ADMIN_PASSWORD=admin
    POSTGRES_READONLY_USERNAME=postgres
    POSTGRES_READONLY_PASSWORD=postgres

    PGADMIN_EMAIL=example@email.com
    PGADMIN_PASSWORD=pgadmin

    DOCKER_DATA=/absolute/path/to/bind-mount-data
    ```

    > **Note:**
    > `DOCKER_DATA` is the base directory used only by Orthanc **bind mounts**. Use an absolute path, and make sure it exists and is writable by Docker. PostgreSQL and pgAdmin data use Docker **named volumes** instead.

    > **Note:**  
    > `POSTGRES_READONLY_USERNAME` and `POSTGRES_READONLY_PASSWORD` define a read-only PostgreSQL role created at database initialization. This role has `SELECT`-only access and is intended for common pgAdmin users and query scripts. It is **not** used by Orthanc itself.

2. Start the service:

    ```bash
    docker compose up --build
    ```

    Navigate the Orthanc Explorer at <http://localhost/origin> and <http://localhost/anon>. To view the databases, you can check <http://localhost/pgadmin>.


3. Stop and remove containers:

    ```bash
    docker compose down
    ```

    > **Note:**  
    > This project uses **bind mounts** for Orthanc storage. Running `docker compose down -v` does not remove bind-mounted files.
    > If you need a clean Orthanc state, remove the bind-mounted directories manually.
    > To remove Docker **named volumes** (for PostgreSQL and pgAdmin data), add the `-v` flag. Remember to use this after changing `.env` credentials to avoid authentication errors.

## Python environment

Create and activate the Conda environment from `environment.yml`:

```bash
conda env create -f environment.yml
conda activate micpacs-demo
```

To update:

```bash
conda env update -f environment.yml --prune
```

## Demo Workflow

This demo uses a small sample from the [RSNA Pneumonia Detection Challenge](https://www.kaggle.com/c/rsna-pneumonia-detection-challenge). The challenge dataset contains chest radiographs with labels related to pneumonia findings, including **Lung Opacity**, **No Lung Opacity / Not Normal**, and **Normal**. The labels are used here to create example target and control groups. This workflow is for demonstrating PACS operations and matching, not for clinical use.

### 1. Get access to the dataset

You need a Kaggle account, must accept the competition rules, and must configure Kaggle authentication for KaggleHub. The dataset is not included in this repository. Follow KaggleHub's [authentication instructions](https://github.com/Kaggle/kagglehub#authentication) if you have not configured Kaggle access on this machine.

> **Note:**  
> The RSNA challenge data is accessed from Kaggle and remains subject to the competition's terms and data-use conditions. Do not redistribute downloaded data unless those terms explicitly allow it.

### 2. Start MICPACS and upload the demo sample

Start the services as described above, then run the setup script from the repository root:

```bash
python setup.py
```

The script downloads the competition data through KaggleHub and draws a reproducible random sample of 100 records. From that sample, it selects 10 **Lung Opacity**, 10 **No Lung Opacity / Not Normal**, and 15 **Normal** records for the demo cohort, saving their labels to `data/demo.csv`. It sets each sampled DICOM's `StudyDescription` to its class label and uploads all 100 records to the **Origin PACS** with the dataset origin recorded as metadata. The 35 demo-cohort records are uploaded with the additional custom attribute `demo=true`, so they can be queried independently.

### 3. Run interactive Streamlit demo

The Streamlit app provides an interactive control-matching workflow. It runs outside the MICPACS containers and connects to the Origin and Anon REST APIs. The machine running Streamlit must be able to reach the published MICPACS URLs. Run from the repository root:

```bash
streamlit run apps/demo.py
```

Enter the full Origin and Anon URLs in the sidebar (for example `http://localhost/origin` and `http://localhost/anon`) together with an authenticated Orthanc account. The app presents target selection, control search, matching, statistics, and downloads as sequential steps.

## Additional Scripts

The repository also includes general-purpose scripts for uploading DICOM files, querying PACS resources, and downloading instances. Run a script with `--help` to see its available options. For example:

```bash
python scripts/upload.py --help
python scripts/query.py --help
python scripts/download.py --help
```

## Citation
