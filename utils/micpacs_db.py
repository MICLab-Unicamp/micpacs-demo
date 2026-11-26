"""
================================================================
MICPACS Custom Database Utilities

Stores original/anonymized ID mappings in micpacs-db PostgreSQL.
================================================================
"""
import time
from psycopg_pool import ConnectionPool
from psycopg.types.json import Json

import logging
logger = logging.getLogger(__name__)


class MICPACSDB:
    """
    Database helper for the micpacs-db.
    Uses a psycopg connection pool for all database access.
    """
    def __init__(
        self,
        dbname: str,
        user: str,
        password: str,
        host: str = "micpacs-db",
        port: int = 5432,
        pool_min_size: int = 1,
        pool_max_size: int = 5,
        pool_timeout: float = 10.0,
        pool_init_attempts: int = 5,
        pool_init_delay: float = 2.0,
    ) -> None:
        """
        Initializes the MICPACSDB instance and attempts to create a connection pool.
        Args:
            dbname (str): The name of the database to connect to.
            user (str): The username for database authentication.
            password (str): The password for database authentication.
            host (str, optional): The database host. Defaults to "micpacs-db".
            port (int, optional): The database port. Defaults to 5432.
            pool_min_size (int, optional): Minimum number of connections in the pool. Defaults to 1.
            pool_max_size (int, optional): Maximum number of connections in the pool. Defaults to 5.
            pool_timeout (float, optional): Timeout in seconds for acquiring a connection from the pool. Defaults to 10.0.
            pool_init_attempts (int, optional): Number of attempts to initialize the connection pool on startup. Defaults to 5.
            pool_init_delay (float, optional): Delay in seconds between connection pool initialization attempts. Defaults to 2.0.
        """
        self.host = host
        self.port = port
        self.dbname = dbname
        self.user = user
        self.password = password
        self.pool_min_size = pool_min_size
        self.pool_max_size = pool_max_size
        self.pool_timeout = pool_timeout
        self.pool_init_attempts = pool_init_attempts
        self.pool_init_delay = pool_init_delay
        self.pool = None
        self.initialize_pool()


    def build_conninfo(self) -> str:
        # NOTE: https://www.postgresql.org/docs/current/libpq-connect.html#LIBPQ-PARAMKEYWORDS
        return (
            f"host={self.host} "
            f"port={self.port} "
            f"dbname={self.dbname} "
            f"user={self.user} "
            f"password={self.password}"
        )


    def create_pool(self):
        """Creates a new connection pool. Raises an exception if the pool cannot be created."""
        conninfo = self.build_conninfo()
        self.pool = ConnectionPool(
            conninfo=conninfo,
            min_size=self.pool_min_size,
            max_size=self.pool_max_size,
            timeout=self.pool_timeout,
            open=True,
            check=ConnectionPool.check_connection,
            name="micpacs-db",
        )
        self.pool.wait()
        logger.debug("Connection pool to micpacs-db initialized successfully.")


    def initialize_pool(self) -> bool:
        """
        Initializes the connection pool with retries. Returns True if the pool is ready, False otherwise.
        """
        if self.pool is not None:
            return True
        for attempt in range(1, self.pool_init_attempts + 1):
            try:
                self.create_pool()
                return True
            except Exception as exc:
                logger.warning(f"micpacs-db pool init failed (attempt {attempt}/{self.pool_init_attempts}): {exc}")
                if attempt < self.pool_init_attempts:
                    time.sleep(self.pool_init_delay)
        logger.error("micpacs-db pool failed to initialize after %s attempts.", self.pool_init_attempts)
        return False


    def close_pool(self):
        """Closes the pool if it exists."""
        try:
            if self.pool is not None:
                self.pool.close()
                self.pool = None
                logger.info("Database connection pool closed successfully.")
            else:
                logger.warning("Attempted to close database connection pool, but it was not initialized.")
        except Exception as exc:
            logger.error("Error occurred while closing the database connection: %s", exc)


    def test_connection(self) -> bool:
        """Tests the database connection by acquiring a connection from the pool and executing a simple query."""
        try:
            if self.pool is None:
                logger.error("Connection pool is not initialized.")
                return False
            with self.pool.connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute("SELECT 1;")
                    result = cursor.fetchone()
                    if result is None or result[0] != 1:
                        logger.error("Unexpected result from test query: %s", result)
                        return False
            logger.debug("Database connection test succeeded.")
            return True
        except Exception as exc:
            logger.error("Database connection test failed: %s", exc)
            return False


    @staticmethod
    def check_all_orthanc_ids(orthanc_ids: dict) -> bool:
        """
        Checks if all Orthanc IDs in the given dictionary are present and non-empty.
        Args:
            orthanc_ids (dict): A dictionary containing Orthanc IDs with keys "patient_id", "study_id", "series_id", and "instance_id".
        Returns:
            bool: True if all required Orthanc IDs are present and non-empty, False otherwise.
        """
        required_keys = ["patient_id", "study_id", "series_id", "instance_id"]
        return all(orthanc_ids.get(key) for key in required_keys)


    @staticmethod
    def check_all_dicom_ids(dicom_ids: dict) -> bool:
        """
        Checks if all DICOM IDs in the given dictionary are present and non-empty.
        Args:
            dicom_ids (dict): A dictionary containing DICOM IDs with keys "PatientID", "StudyInstanceUID", "SeriesInstanceUID", and "SOPInstanceUID".
        Returns:
            bool: True if all required DICOM IDs are present and non-empty, False otherwise.
        """
        required_keys = ["PatientID", "StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID"]
        return all(dicom_ids.get(key) for key in required_keys)


    def check_resource_is_mapped(self, resource_level: str, original_orthanc_id: str) -> bool:
        """
        Checks if a resource with the given original Orthanc ID is already mapped in micpacs-db.
        Args:
            resource_level (str): The Orthanc resource level ('patient', 'study', 'series', or 'instance').
            original_orthanc_id (str): The original Orthanc ID to check.
        Returns:
            bool: True if the resource is mapped, False otherwise.
        """
        lookup_config = {
            "patient": ("patient", "original_orthanc_patient_id"),
            "study": ("study", "original_orthanc_study_id"),
            "series": ("series", "original_orthanc_series_id"),
            "instance": ("instance", "original_orthanc_instance_id"),
        }
        config = lookup_config.get(resource_level)
        if config is None:
            logger.error("Unsupported resource level for mapping check: %s", resource_level)
            return False

        table_name, original_column = config
        try:
            if self.pool is None:
                raise RuntimeError("Database connection pool is closed.")
            with self.pool.connection() as db_connection:
                with db_connection.cursor() as cursor:
                    cursor.execute(
                        f"""
                        SELECT 1
                        FROM {table_name}
                        WHERE {original_column} = %s
                        """,
                        (original_orthanc_id,),
                    )
                    return cursor.fetchone() is not None
        except Exception as exc:
            logger.error("Error checking if resource is mapped for %s ID %s: %s", resource_level, original_orthanc_id, exc)
            return False


    def insert_new_instance(
        self,
        original_orthanc_ids: dict,
        original_dicom_ids: dict,
    ) -> dict | bool:
        """
        Inserts a new instance ID into micpacs-db when a new instance is uploaded to Orthanc.
        Args:
            original_orthanc_ids (dict): A dictionary containing the original Orthanc IDs.
                Expected keys: "patient_id", "study_id", "series_id", "instance_id".
            original_dicom_ids (dict): A dictionary containing the original DICOM tags.
                Expected keys: "PatientID", "StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID".
        Returns:
            dict | bool: A dictionary containing the micpacs-db IDs for the patient, study, series, and instance, or False if an error occurs.
        """
        if not self.check_all_orthanc_ids(original_orthanc_ids):
            logger.error("Original Orthanc IDs must not be empty.")
            return False
        if not self.check_all_dicom_ids(original_dicom_ids):
            logger.error("Original DICOM IDs must not be empty.")
            return False

        try:
            if self.pool is None:
                raise RuntimeError("Database connection pool is closed.")
            with self.pool.connection() as db_connection:
                with db_connection.transaction():
                    with db_connection.cursor() as cursor:
                        # Insert patient
                        cursor.execute(
                            """
                            WITH inserted AS (
                                INSERT INTO patient (
                                    original_orthanc_patient_id,
                                    original_dicom_patient_id
                                )
                                VALUES (%s, %s)
                                ON CONFLICT DO NOTHING
                                RETURNING db_patient_id
                            )
                            SELECT db_patient_id FROM inserted
                            UNION ALL
                            SELECT db_patient_id
                            FROM patient
                            WHERE original_orthanc_patient_id = %s AND original_dicom_patient_id = %s
                            LIMIT 1;
                            """,
                            (
                                original_orthanc_ids["patient_id"],
                                original_dicom_ids["PatientID"],
                                original_orthanc_ids["patient_id"],
                                original_dicom_ids["PatientID"],
                            ),
                        )
                        row = cursor.fetchone()
                        if row is None:
                            logger.error("Could not resolve db_patient_id after UPSERT.")
                            return False
                        db_patient_id = row[0]

                        # Insert study
                        cursor.execute(
                            """
                            WITH inserted AS (
                                INSERT INTO study (
                                    db_patient_id,
                                    original_orthanc_study_id,
                                    original_dicom_study_id
                                )
                                VALUES (%s, %s, %s)
                                ON CONFLICT DO NOTHING
                                RETURNING db_study_id
                            )
                            SELECT db_study_id FROM inserted
                            UNION ALL
                            SELECT db_study_id
                            FROM study
                            WHERE original_orthanc_study_id = %s AND original_dicom_study_id = %s
                            LIMIT 1;
                            """,
                            (
                                db_patient_id,
                                original_orthanc_ids["study_id"],
                                original_dicom_ids["StudyInstanceUID"],
                                original_orthanc_ids["study_id"],
                                original_dicom_ids["StudyInstanceUID"],
                            ),
                        )
                        row = cursor.fetchone()
                        if row is None:
                            logger.error("Could not resolve db_study_id after UPSERT.")
                            return False
                        db_study_id = row[0]

                        # Insert series
                        cursor.execute(
                            """
                            WITH inserted AS (
                                INSERT INTO series (
                                    db_study_id,
                                    original_orthanc_series_id,
                                    original_dicom_series_id
                                )
                                VALUES (%s, %s, %s)
                                ON CONFLICT DO NOTHING
                                RETURNING db_series_id
                            )
                            SELECT db_series_id FROM inserted
                            UNION ALL
                            SELECT db_series_id
                            FROM series
                            WHERE original_orthanc_series_id = %s AND original_dicom_series_id = %s
                            LIMIT 1;
                            """,
                            (
                                db_study_id,
                                original_orthanc_ids["series_id"],
                                original_dicom_ids["SeriesInstanceUID"],
                                original_orthanc_ids["series_id"],
                                original_dicom_ids["SeriesInstanceUID"],
                            ),
                        )
                        row = cursor.fetchone()
                        if row is None:
                            logger.error("Could not resolve db_series_id after UPSERT.")
                            return False
                        db_series_id = row[0]

                        # Insert instance
                        cursor.execute(
                            """
                            WITH inserted AS (
                                INSERT INTO instance (
                                    db_series_id,
                                    original_orthanc_instance_id,
                                    original_dicom_instance_id
                                )
                                VALUES (%s, %s, %s)
                                ON CONFLICT DO NOTHING
                                RETURNING db_instance_id
                            )
                            SELECT db_instance_id FROM inserted
                            UNION ALL
                            SELECT db_instance_id
                            FROM instance
                            WHERE original_orthanc_instance_id = %s AND original_dicom_instance_id = %s
                            LIMIT 1;
                            """,
                            (
                                db_series_id,
                                original_orthanc_ids["instance_id"],
                                original_dicom_ids["SOPInstanceUID"],
                                original_orthanc_ids["instance_id"],
                                original_dicom_ids["SOPInstanceUID"],
                            ),
                        )
                        row = cursor.fetchone()
                        if row is None:
                            logger.error("Could not resolve db_instance_id after UPSERT.")
                            return False
                        db_instance_id = row[0]

                        # Insert study metadata
                        cursor.execute(
                            """
                            INSERT INTO study_metadata (db_study_id)
                            VALUES (%s)
                            ON CONFLICT (db_study_id)
                            DO UPDATE SET updated_at = NOW();
                            """,
                            (db_study_id,),
                        )
            return {
                "db_patient_id": db_patient_id,
                "db_study_id": db_study_id,
                "db_series_id": db_series_id,
                "db_instance_id": db_instance_id,
            }
        except Exception as exc:
            logger.error("Could not insert new instance mapping: %s", exc)
            return False


    def map_anonymized_data(
        self,
        original_orthanc_instance_id: str,
        anonymized_orthanc_ids: dict,
        anonymized_dicom_ids: dict,
    ) -> dict | bool:
        """
        Maps original and anonymized instance IDs and tags in micpacs-db for traceability.
        Assumes original identifiers were already inserted previously.
        Args:
            original_orthanc_instance_id (str): The original Orthanc instance ID.
            anonymized_orthanc_ids (dict): A dictionary containing the anonymized Orthanc IDs.
                Expected keys: "patient_id", "study_id", "series_id", "instance_id".
            anonymized_dicom_ids (dict): A dictionary containing the anonymized DICOM tags.
                Expected keys: "PatientID", "StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID".
        Returns:
            dict | bool: A dictionary containing the micpacs-db IDs for the patient, study, series, and instance, or False if an error occurs.
        """
        if not self.check_all_orthanc_ids(anonymized_orthanc_ids):
            logger.error("Anonymized Orthanc IDs must not be empty.")
            return False
        if not self.check_all_dicom_ids(anonymized_dicom_ids):
            logger.error("Anonymized DICOM IDs must not be empty.")
            return False

        try:
            if self.pool is None:
                raise RuntimeError("Database connection pool is closed.")
            with self.pool.connection() as db_connection:
                with db_connection.transaction():
                    with db_connection.cursor() as cursor:
                        # Resolve hierarchy from an original instance that must already exist.
                        cursor.execute(
                            """
                            SELECT
                                instance.db_instance_id,
                                instance.db_series_id,
                                series.db_study_id,
                                study.db_patient_id
                            FROM instance
                            JOIN series ON series.db_series_id = instance.db_series_id
                            JOIN study ON study.db_study_id = series.db_study_id
                            WHERE instance.original_orthanc_instance_id = %s
                            """,
                            (original_orthanc_instance_id,),
                        )
                        hierarchy = cursor.fetchone()
                        if hierarchy is None:
                            logger.error(
                                "Original instance not found in instance for orthanc_id=%s",
                                original_orthanc_instance_id,
                            )
                            return False

                        db_instance_id, db_series_id, db_study_id, db_patient_id = hierarchy

                        # Update instance anonymization fields.
                        cursor.execute(
                            """
                            UPDATE instance
                            SET
                                anonymized_orthanc_instance_id = %s,
                                anonymized_dicom_instance_id = %s,
                                anonymized_at = COALESCE(anonymized_at, NOW()),
                                updated_at = NOW()
                            WHERE db_instance_id = %s
                            """,
                            (
                                anonymized_orthanc_ids["instance_id"],
                                anonymized_dicom_ids["SOPInstanceUID"],
                                db_instance_id,
                            ),
                        )

                        # Update series anonymization fields.
                        cursor.execute(
                            """
                            UPDATE series
                            SET
                                anonymized_orthanc_series_id = %s,
                                anonymized_dicom_series_id = %s,
                                anonymized_at = COALESCE(anonymized_at, NOW()),
                                updated_at = NOW()
                            WHERE db_series_id = %s
                            """,
                            (
                                anonymized_orthanc_ids["series_id"],
                                anonymized_dicom_ids["SeriesInstanceUID"],
                                db_series_id,
                            ),
                        )

                        # Update study anonymization fields.
                        cursor.execute(
                            """
                            UPDATE study
                            SET
                                anonymized_orthanc_study_id = %s,
                                anonymized_dicom_study_id = %s,
                                anonymized_at = COALESCE(anonymized_at, NOW()),
                                updated_at = NOW()
                            WHERE db_study_id = %s
                            """,
                            (
                                anonymized_orthanc_ids["study_id"],
                                anonymized_dicom_ids["StudyInstanceUID"],
                                db_study_id,
                            ),
                        )

                        # Update patient anonymization fields for the patient linked to this study.
                        cursor.execute(
                            """
                            UPDATE patient
                            SET
                                anonymized_orthanc_patient_id = %s,
                                anonymized_dicom_patient_id = %s,
                                anonymized_at = COALESCE(anonymized_at, NOW()),
                                updated_at = NOW()
                            WHERE db_patient_id = %s
                            """,
                            (
                                anonymized_orthanc_ids["patient_id"],
                                anonymized_dicom_ids["PatientID"],
                                db_patient_id,
                            ),
                        )
            return {
                "db_patient_id": db_patient_id,
                "db_study_id": db_study_id,
                "db_series_id": db_series_id,
                "db_instance_id": db_instance_id,
            }
        except Exception as exc:
            logger.error("Could not map anonymized data: %s", exc)
            return False


    def update_study_metadata(
        self,
        ID: str | int,
        data_origin: str = None,
        attributes: dict = None,
    ) -> bool:
        """
        Updates study metadata in micpacs-db.
        Args:
            ID (int): A micpacs-db identifier for the study to update. Can be "db_study_id" or any of the original/anonymized Orthanc or DICOM study IDs (the function will resolve it).
            data_origin (str, optional): The origin of the data (e.g., researcher, doctor). Defaults to None.
            attributes (dict, optional): A dictionary containing additional attributes for the study. Defaults to None.
        Returns:
            bool: True if the data was updated successfully, False otherwise.
        """
        try:
            if self.pool is None:
                raise RuntimeError("Database connection pool is closed.")
            with self.pool.connection() as db_connection:
                with db_connection.transaction():
                    with db_connection.cursor() as cursor:
                        # Get db_study_id from any of the possible IDs
                        cursor.execute(
                            """
                            SELECT db_study_id
                            FROM study
                            WHERE original_orthanc_study_id = %s OR anonymized_orthanc_study_id = %s OR original_dicom_study_id = %s OR anonymized_dicom_study_id = %s
                            """,
                            (ID, ID, ID, ID),
                        )
                        row = cursor.fetchone()
                        if row is None:
                            db_study_id = ID        # Try interpreting ID directly as db_study_id
                        else:
                            db_study_id = row[0]    # Get the selected db_study_id

                        # Get current attributes for merging
                        cursor.execute(
                            """
                            SELECT attributes
                            FROM study_metadata
                            WHERE db_study_id = %s
                            FOR UPDATE
                            """,
                            (db_study_id,),
                        )

                        row = cursor.fetchone()
                        if row is None:
                            logger.error("study_metadata not found for db_study_id=%s", db_study_id)
                            return False
                        current_attributes = row[0]

                        # For attributes dict, merge existing and new attributes
                        if attributes is not None:
                            merged_attributes = {**(current_attributes or {}), **attributes}
                        else:
                            merged_attributes = current_attributes

                        # Update the study_metadata
                        # Use COALESCE to only update data_origin if a new value is provided, otherwise keep the existing one
                        cursor.execute(
                            """
                            UPDATE study_metadata
                            SET
                                data_origin = COALESCE(%s, data_origin),
                                attributes = %s,
                                updated_at = NOW()
                            WHERE db_study_id = %s
                            """,
                            (
                                data_origin,
                                Json(merged_attributes) if merged_attributes is not None else None,
                                db_study_id,
                            ),
                        )
            return True
        except Exception as exc:
            logger.error("Could not update study metadata: %s", exc)
            return False


    def filter_orthanc_ids_by_study_metadata(
        self,
        resource_level: str,
        orthanc_ids: list[str],
        data_origin: str | None = None,
        attributes: dict | None = None,
        pacs_instance: str = "origin",
    ) -> set[str]:
        """
        Return candidate Orthanc IDs whose associated study matches metadata filters.

        For patient-level results, a patient matches when any associated study matches.
        Attribute matching uses PostgreSQL JSONB containment (stored attributes may
        contain additional keys beyond those supplied in the filter).
        """
        if resource_level not in {"patient", "study", "series", "instance"}:
            raise ValueError(f"Unsupported resource level: {resource_level}")
        if pacs_instance not in {"origin", "anon"}:
            raise ValueError(f"Unsupported PACS instance: {pacs_instance}")
        if not isinstance(orthanc_ids, list):
            raise TypeError("orthanc_ids must be a list")
        if data_origin is None and not attributes:
            raise ValueError("At least one study metadata filter is required")
        if not orthanc_ids:
            return set()

        pacs = "original" if pacs_instance == "origin" else "anonymized"
        resource_queries = {
            "patient": f"""
                SELECT DISTINCT p.{pacs}_orthanc_patient_id
                FROM patient AS p
                JOIN study AS s ON s.db_patient_id = p.db_patient_id
                JOIN study_metadata AS sm ON sm.db_study_id = s.db_study_id
                WHERE p.{pacs}_orthanc_patient_id = ANY(%s)
            """,
            "study": f"""
                SELECT DISTINCT s.{pacs}_orthanc_study_id
                FROM study AS s
                JOIN study_metadata AS sm ON sm.db_study_id = s.db_study_id
                WHERE s.{pacs}_orthanc_study_id = ANY(%s)
            """,
            "series": f"""
                SELECT DISTINCT sr.{pacs}_orthanc_series_id
                FROM series AS sr
                JOIN study AS s ON s.db_study_id = sr.db_study_id
                JOIN study_metadata AS sm ON sm.db_study_id = s.db_study_id
                WHERE sr.{pacs}_orthanc_series_id = ANY(%s)
            """,
            "instance": f"""
                SELECT DISTINCT i.{pacs}_orthanc_instance_id
                FROM instance AS i
                JOIN series AS sr ON sr.db_series_id = i.db_series_id
                JOIN study AS s ON s.db_study_id = sr.db_study_id
                JOIN study_metadata AS sm ON sm.db_study_id = s.db_study_id
                WHERE i.{pacs}_orthanc_instance_id = ANY(%s)
            """,
        }
        conditions = []
        parameters = [orthanc_ids]
        if data_origin is not None:
            conditions.append("sm.data_origin = %s")
            parameters.append(data_origin)
        if attributes:
            conditions.append("sm.attributes @> %s::jsonb")
            parameters.append(Json(attributes))

        query = resource_queries[resource_level] + " AND " + " AND ".join(conditions)
        if self.pool is None:
            raise RuntimeError("Database connection pool is closed.")
        with self.pool.connection() as db_connection:
            with db_connection.cursor() as cursor:
                cursor.execute(query, parameters)
                return {row[0] for row in cursor.fetchall() if row[0] is not None}


    def update_instance_upload_path(
        self,
        original_orthanc_instance_id: str,
        upload_path: str,
    ) -> bool | None:
        """
        Updates instance.upload_path for one original Orthanc instance ID.
        Returns True if updated, None if mapping does not exist, False on errors.
        """
        if upload_path is None:
            logger.warning("upload_path is None, skipping update for instance %s", original_orthanc_instance_id)
            return False
        try:
            if self.pool is None:
                raise RuntimeError("Database connection pool is closed.")
            with self.pool.connection() as db_connection:
                with db_connection.transaction():
                    with db_connection.cursor() as cursor:
                        cursor.execute(
                            """
                            UPDATE instance
                            SET
                                upload_paths = CASE
                                    WHEN upload_paths ? ((%s)::text) THEN upload_paths
                                    ELSE upload_paths || jsonb_build_array((%s)::text)
                                END,
                                updated_at = NOW()
                            WHERE original_orthanc_instance_id = %s
                            RETURNING db_instance_id
                            """,
                            (
                                upload_path,
                                upload_path,
                                original_orthanc_instance_id,
                            ),
                        )
                        row = cursor.fetchone()
                        if row is None:
                            logger.warning(
                                "No instance mapping found in instance for original_orthanc_instance_id=%s when trying to update upload_path. This may indicate that the instance was not inserted yet.",
                                original_orthanc_instance_id,
                            )
                            return None
            return True
        except Exception as exc:
            logger.error(
                "Could not update upload_path for instance %s: %s",
                original_orthanc_instance_id,
                exc,
            )
            return False


    def delete_resource(
            self,
            resource_level: str,
            original_orthanc_id: str
    ) -> tuple | None:
        """
        Deletes a resource mapping from micpacs-db using original Orthanc IDs.
        Returns a tuple of (db_id, original_orthanc_id, anonymized_orthanc_id) if the mapping was found and deleted, or None if not found or an error occurs.
        """
        try:
            if self.pool is None:
                raise RuntimeError("Database connection pool is closed.")
            with self.pool.connection() as db_connection:
                with db_connection.transaction():
                    with db_connection.cursor() as cursor:
                        anonymized_orthanc_id = None

                        if resource_level == "instance":
                            cursor.execute(
                                """
                                SELECT db_instance_id, anonymized_orthanc_instance_id
                                FROM instance
                                WHERE original_orthanc_instance_id = %s
                                """,
                                (original_orthanc_id,),
                            )
                            row = cursor.fetchone()
                            db_id, anonymized_orthanc_id = row if row else (None, None)

                            cursor.execute(
                                """
                                DELETE FROM instance
                                WHERE original_orthanc_instance_id = %s
                                """,
                                (original_orthanc_id,),
                            )

                        elif resource_level == "series":
                            cursor.execute(
                                """
                                SELECT db_series_id, anonymized_orthanc_series_id
                                FROM series
                                WHERE original_orthanc_series_id = %s
                                """,
                                (original_orthanc_id,),
                            )
                            row = cursor.fetchone()
                            db_id, anonymized_orthanc_id = row if row else (None, None)

                            cursor.execute(
                                """
                                DELETE FROM series
                                WHERE original_orthanc_series_id = %s
                                  AND NOT EXISTS (
                                      SELECT 1
                                      FROM instance
                                      WHERE instance.db_series_id = series.db_series_id
                                  )
                                """,
                                (original_orthanc_id,),
                            )

                        elif resource_level == "study":
                            cursor.execute(
                                """
                                SELECT db_study_id, anonymized_orthanc_study_id
                                FROM study
                                WHERE original_orthanc_study_id = %s
                                """,
                                (original_orthanc_id,),
                            )
                            row = cursor.fetchone()
                            db_id, anonymized_orthanc_id = row if row else (None, None)

                            cursor.execute(
                                """
                                DELETE FROM study
                                WHERE original_orthanc_study_id = %s
                                  AND NOT EXISTS (
                                      SELECT 1
                                      FROM series
                                      WHERE series.db_study_id = study.db_study_id
                                  )
                                """,
                                (original_orthanc_id,),
                            )

                        elif resource_level == "patient":
                            cursor.execute(
                                """
                                SELECT db_patient_id, anonymized_orthanc_patient_id
                                FROM patient
                                WHERE original_orthanc_patient_id = %s
                                """,
                                (original_orthanc_id,),
                            )
                            row = cursor.fetchone()
                            db_id, anonymized_orthanc_id = row if row else (None, None)

                            cursor.execute(
                                """
                                DELETE FROM patient
                                WHERE original_orthanc_patient_id = %s
                                  AND NOT EXISTS (
                                      SELECT 1
                                      FROM study
                                      WHERE study.db_patient_id = patient.db_patient_id
                                  )
                                """,
                                (original_orthanc_id,),
                            )
                        else:
                            logger.error("Unsupported resource level for delete: %s", resource_level)
                            return None
                        return db_id, original_orthanc_id, anonymized_orthanc_id
            return None
        except Exception as exc:
            logger.error(
                "Could not delete resource mapping for %s (%s): %s",
                resource_level,
                original_orthanc_id,
                exc,
            )
            return None


    def get_original_orthanc_id(self, resource_level: str, anonymized_orthanc_id: str) -> str | None:
        """
        Resolves an anonymized Orthanc resource ID to the original Orthanc ID.
        Args:
            resource_level (str): The Orthanc resource level ('patient', 'study', 'series', or 'instance').
            anonymized_orthanc_id (str): The anonymized Orthanc ID.
        Returns:
            str | None: The original Orthanc ID, or None if not found.
        """
        lookup_config = {
            "patient": ("patient", "original_orthanc_patient_id", "anonymized_orthanc_patient_id"),
            "study": ("study", "original_orthanc_study_id", "anonymized_orthanc_study_id"),
            "series": ("series", "original_orthanc_series_id", "anonymized_orthanc_series_id"),
            "instance": ("instance", "original_orthanc_instance_id", "anonymized_orthanc_instance_id"),
        }
        config = lookup_config.get(resource_level)
        if config is None:
            logger.error("Unsupported resource level for original Orthanc ID lookup: %s", resource_level)
            return None

        table_name, original_column, anonymized_column = config
        try:
            if self.pool is None:
                raise RuntimeError("Database connection pool is closed.")
            with self.pool.connection() as db_connection:
                with db_connection.cursor() as cursor:
                    cursor.execute(
                        f"""
                        SELECT {original_column}
                        FROM {table_name}
                        WHERE {anonymized_column} = %s
                        """,
                        (anonymized_orthanc_id,),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        logger.warning(
                            "No original Orthanc ID mapping found for anonymized %s ID: %s",
                            resource_level,
                            anonymized_orthanc_id,
                        )
                        return None
                    return row[0]
        except Exception as exc:
            logger.error("Could not resolve original Orthanc ID: %s", exc)
            return None


    def get_anonymized_orthanc_id(self, resource_level: str, original_orthanc_id: str) -> str | None:
        """
        Resolves an original Orthanc resource ID to the anonymized Orthanc ID.
        Args:
            resource_level (str): The Orthanc resource level ('patient', 'study', 'series', or 'instance').
            original_orthanc_id (str): The original Orthanc ID.
        Returns:
            str | None: The anonymized Orthanc ID, or None if not found.
        """
        lookup_config = {
            "patient": ("patient", "original_orthanc_patient_id", "anonymized_orthanc_patient_id"),
            "study": ("study", "original_orthanc_study_id", "anonymized_orthanc_study_id"),
            "series": ("series", "original_orthanc_series_id", "anonymized_orthanc_series_id"),
            "instance": ("instance", "original_orthanc_instance_id", "anonymized_orthanc_instance_id"),
        }
        config = lookup_config.get(resource_level)
        if config is None:
            logger.error("Unsupported resource level for anonymized Orthanc ID lookup: %s", resource_level)
            return None

        table_name, original_column, anonymized_column = config
        try:
            if self.pool is None:
                raise RuntimeError("Database connection pool is closed.")
            with self.pool.connection() as db_connection:
                with db_connection.cursor() as cursor:
                    cursor.execute(
                        f"""
                        SELECT {anonymized_column}
                        FROM {table_name}
                        WHERE {original_column} = %s
                        """,
                        (original_orthanc_id,),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        logger.warning(
                            "No anonymized Orthanc ID mapping found for original %s ID: %s",
                            resource_level,
                            original_orthanc_id,
                        )
                        return None
                    return row[0]
        except Exception as exc:
            logger.error("Could not resolve anonymized Orthanc ID: %s", exc)
            return None


    def get_parents_ids(self, resource_level: str, orthanc_id: str, pacs_instance: str) -> dict | None:
        """
        Retrieves the parent IDs for a given resource based on its Orthanc ID.
        For example, for a series ID, it retrieves the corresponding study and patient IDs.
        Args:
            resource_level (str): The Orthanc resource level ('patient', 'study', 'series', or 'instance').
            orthanc_id (str): The Orthanc ID of the resource.
            pacs_instance (str): Which PACS namespace to query: 'origin' or 'anon'.
        Returns:
            dict | None: A dictionary containing the resource and parent IDs for the selected PACS namespace, or None if not found or an error occurs.
        """
        if pacs_instance not in ["origin", "anon"]:
            logger.error("Unsupported PACS instance for parents IDs lookup: %s", pacs_instance)
            return None

        pacs = "original" if pacs_instance == "origin" else "anonymized"
        try:
            if self.pool is None:
                raise RuntimeError("Database connection pool is closed.")
            with self.pool.connection() as db_connection:
                with db_connection.cursor() as cursor:
                    if resource_level == "instance":
                        cursor.execute(
                            f"""
                            SELECT
                                instance.{pacs}_orthanc_instance_id,
                                series.{pacs}_orthanc_series_id,
                                study.{pacs}_orthanc_study_id,
                                patient.{pacs}_orthanc_patient_id
                            FROM instance
                            JOIN series ON series.db_series_id = instance.db_series_id
                            JOIN study ON study.db_study_id = series.db_study_id
                            JOIN patient ON patient.db_patient_id = study.db_patient_id
                            WHERE instance.{pacs}_orthanc_instance_id = %s
                            """,
                            (orthanc_id,),
                        )
                        row = cursor.fetchone()
                        if row is None:
                            logger.warning("No mapping found for %s instance Orthanc ID: %s", pacs_instance, orthanc_id)
                            return None
                        return {
                            "instance_id": row[0],
                            "series_id": row[1],
                            "study_id": row[2],
                            "patient_id": row[3],
                        }
                    elif resource_level == "series":
                        cursor.execute(
                            f"""
                            SELECT
                                series.{pacs}_orthanc_series_id,
                                study.{pacs}_orthanc_study_id,
                                patient.{pacs}_orthanc_patient_id
                            FROM series
                            JOIN study ON study.db_study_id = series.db_study_id
                            JOIN patient ON patient.db_patient_id = study.db_patient_id
                            WHERE series.{pacs}_orthanc_series_id = %s
                            """,
                            (orthanc_id,),
                        )
                        row = cursor.fetchone()
                        if row is None:
                            logger.warning("No mapping found for %s series Orthanc ID: %s", pacs_instance, orthanc_id)
                            return None
                        return {
                            "series_id": row[0],
                            "study_id": row[1],
                            "patient_id": row[2],
                        }
                    elif resource_level == "study":
                        cursor.execute(
                            f"""
                            SELECT
                                study.{pacs}_orthanc_study_id,
                                patient.{pacs}_orthanc_patient_id
                            FROM study
                            JOIN patient ON patient.db_patient_id = study.db_patient_id
                            WHERE study.{pacs}_orthanc_study_id = %s
                            """,
                            (orthanc_id,),
                        )
                        row = cursor.fetchone()
                        if row is None:
                            logger.warning("No mapping found for %s study Orthanc ID: %s", pacs_instance, orthanc_id)
                            return None
                        return {
                            "study_id": row[0],
                            "patient_id": row[1],
                        }
                    elif resource_level == "patient":
                        return {"patient_id": orthanc_id}
        except Exception as exc:
            logger.error("Could not retrieve parents IDs for %s with Orthanc ID %s: %s", resource_level, orthanc_id, exc)
            return None