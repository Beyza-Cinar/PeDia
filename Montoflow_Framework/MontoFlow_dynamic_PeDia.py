"""Fixed PeDia adaptation of MontoFlow Dynamic, revised CGM semantics.

Uses the existing DuckDB CANONICAL views, the existing visit crosswalk, and
small Participant metadata matrix. SQL definitions are fixed at development
time from the revised PeDia virtualization plan (v11). No runtime mapper or
ontology traversal is needed here. Raw data and CANONICAL views are untouched.
No time-series RDF is materialized. Regenerate matching R2RML via generator v5.

Scope: ten existing sources. Unknown mixed-record classification is not
inferred. Preserve numeric glucose source values; parse bounds only from
explicit comparator-coded source values.
Verified upload references share static IRIs; bolus identity uses the verified source row index
within each dataset and source table. Other contextual identity conventions are unchanged.
"""
from pathlib import Path
import pandas as pd
import duckdb


# Old generated view names only; never drop raw or canonical tables.
# No CASCADE: unrelated dependencies must not be deleted silently.
OBSOLETE_GENERATED_VIEWS = (
    'cgm_rel_recordsdatasourcesystem_study_visits_source_systems',
    'cgm_rel_occursinstudyperiod_study_visits_study_periods',
    'cgm_rel_determinesparticipantfinalstatus_study_visits_participant_rows',
    'cgm_rel_assignstreatmentarm_study_visits_treatment_arms',
    'cgm_rel_undergoesclinicalmeasurement_participant_rows_fingerstick_measurements',
    'cgm_rel_isassignedtotreatmentarm_participant_rows_treatment_arms',
    'cgm_rel_attendsstudyvisit_participant_rows_study_visits',
    'cgm_rel_isobtainedfromparticipantforglucose_fingerstick_measurements_participant_rows',
    'cgm_rel_performedbyparticipantfordeviceupload_device_uploads_participant_rows',
    'cgm_rel_isusedtocalibratecgm_measurements_calibration_events',
    'cgm_rel_isobtainedduringstudyvisit_measurements_study_visits',
    'cgm_rel_iscalibratedbyfingerstickglucosemeasurement_measurements_fingerstick_measurements',
    'cgm_rel_isassociatedwithstudyvisitforglucose_measurements_study_visits',
    'cgm_fingerstick_measurements',
)

FIXED_SEMANTIC_SQL = (
    r"""
CREATE OR REPLACE VIEW montoflow.basal_participant_rows AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        'https://www.w3id.org/PeDia/resource/Participant/' || url_encode(NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') || '_PEDAP') AS subject_uri,
        NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') || '_' || UPPER(TRIM(c.dataset)) AS participantId,
        NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS sourceParticipantId
    FROM CANONICAL."BasalRateChange" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemBASALRATECHG') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.participantId IS NOT NULL OR x.sourceParticipantId IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.basal_pump_specifications AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        'https://www.w3id.org/PeDia/resource/Insulin%20Pump%20Device%20Specification/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPTandemBASALRATECHG' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Insulin Pump Device Specification'), 1, 16) || '_PEDAP' AS subject_uri,
        NULLIF(regexp_replace(CAST(c."DeviceType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS insulinPumpDeviceType
    FROM CANONICAL."BasalRateChange" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemBASALRATECHG') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.insulinPumpDeviceType IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.basal_rate_changes AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        'https://www.w3id.org/PeDia/resource/Basal%20Rate%20Change/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPTandemBASALRATECHG' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Basal Rate Change'), 1, 16) || '_PEDAP' AS subject_uri,
        COALESCE(try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%d%b%Y:%H:%M:%S.%f'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%d%b%Y:%H:%M:%S'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%Y-%m-%d %H:%M:%S.%f'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%Y-%m-%d %H:%M:%S'),TRY_CAST(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS TIMESTAMP)) AS basalRateChangeDateTime,
        TRY_CAST(NULLIF(regexp_replace(CAST(c."BasalRate" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) AS basalRateValue
    FROM CANONICAL."BasalRateChange" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemBASALRATECHG') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.basalRateChangeDateTime IS NOT NULL OR x.basalRateValue IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.bolus_deliveries AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        'https://www.w3id.org/PeDia/resource/Insulin%20Bolus%20Delivery/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPTandemBolusDelivered' || '|' || 'row:' || CAST(c.source_row_index AS VARCHAR) || '|' || 'Insulin Bolus Delivery'), 1, 16) || '_PEDAP' AS subject_uri,
        CASE WHEN NULLIF(regexp_replace(CAST(c."BolusType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'Automatic' THEN 'https://www.w3id.org/PeDia#InsulinBolusTypeAutomatic' WHEN NULLIF(regexp_replace(CAST(c."BolusType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'Extended' THEN 'https://www.w3id.org/PeDia#InsulinBolusTypeExtended' WHEN NULLIF(regexp_replace(CAST(c."BolusType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'Standard' THEN 'https://www.w3id.org/PeDia#InsulinBolusTypeStandard' ELSE NULL END AS hasInsulinBolusType,
        TRY_CAST(NULLIF(regexp_replace(CAST(c."BolusAmount" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) AS insulinBolusAmount,
        CASE WHEN TRY_CAST(NULLIF(regexp_replace(CAST(c."CarbAmount" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) IS NOT NULL AND TRY_CAST(NULLIF(regexp_replace(CAST(c."CarbAmount" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) = TRUNC(TRY_CAST(NULLIF(regexp_replace(CAST(c."CarbAmount" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE)) THEN TRY_CAST(TRY_CAST(NULLIF(regexp_replace(CAST(c."CarbAmount" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) AS BIGINT) ELSE NULL END AS insulinBolusCarbAmount,
        COALESCE(try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%d%b%Y:%H:%M:%S.%f'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%d%b%Y:%H:%M:%S'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%Y-%m-%d %H:%M:%S.%f'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%Y-%m-%d %H:%M:%S'),TRY_CAST(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS TIMESTAMP)) AS insulinBolusDateTime,
        NULLIF(regexp_replace(CAST(c."DeviceType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS insulinBolusDeviceType,
        CASE WHEN TRY_CAST(NULLIF(regexp_replace(CAST(c."Duration" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) IS NOT NULL AND TRY_CAST(NULLIF(regexp_replace(CAST(c."Duration" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) = TRUNC(TRY_CAST(NULLIF(regexp_replace(CAST(c."Duration" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE)) THEN TRY_CAST(TRY_CAST(NULLIF(regexp_replace(CAST(c."Duration" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) AS BIGINT) ELSE NULL END AS insulinBolusDuration,
        CASE WHEN NULLIF(regexp_replace(CAST(c."ExtendedBolusPortion" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') IN ('Later', 'Now') THEN NULLIF(regexp_replace(CAST(c."ExtendedBolusPortion" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') ELSE NULL END AS insulinBolusExtendedPortion,
        CASE WHEN TRY_CAST(NULLIF(regexp_replace(CAST(c."BolusID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) IS NOT NULL AND TRY_CAST(NULLIF(regexp_replace(CAST(c."BolusID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) = TRUNC(TRY_CAST(NULLIF(regexp_replace(CAST(c."BolusID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE)) THEN TRY_CAST(TRY_CAST(NULLIF(regexp_replace(CAST(c."BolusID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) AS BIGINT) ELSE NULL END AS insulinBolusId
    FROM CANONICAL."BolusDelivery" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemBolusDelivered') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.hasInsulinBolusType IS NOT NULL OR x.insulinBolusAmount IS NOT NULL OR x.insulinBolusCarbAmount IS NOT NULL OR x.insulinBolusDateTime IS NOT NULL OR x.insulinBolusDeviceType IS NOT NULL OR x.insulinBolusDuration IS NOT NULL OR x.insulinBolusExtendedPortion IS NOT NULL OR x.insulinBolusId IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.bolus_participant_rows AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        'https://www.w3id.org/PeDia/resource/Participant/' || url_encode(NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') || '_PEDAP') AS subject_uri,
        NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') || '_' || UPPER(TRIM(c.dataset)) AS participantId,
        NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS sourceParticipantId
    FROM CANONICAL."BolusDelivery" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemBolusDelivered') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.participantId IS NOT NULL OR x.sourceParticipantId IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.bolus_pump_specifications AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        'https://www.w3id.org/PeDia/resource/Insulin%20Pump%20Device%20Specification/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPTandemBolusDelivered' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Insulin Pump Device Specification'), 1, 16) || '_PEDAP' AS subject_uri,
        NULLIF(regexp_replace(CAST(c."DeviceType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS insulinPumpDeviceType
    FROM CANONICAL."BolusDelivery" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemBolusDelivered') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.insulinPumpDeviceType IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_calibration_events AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCalibration')) THEN 'https://www.w3id.org/PeDia/resource/CGM%20Calibration%20Event/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPDexcomClarityCalibration' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'CGM Calibration Event'), 1, 16) || '_PEDAP' WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM')) THEN 'https://www.w3id.org/PeDia/resource/CGM%20Calibration%20Event/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPOtherCGM' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'CGM Calibration Event'), 1, 16) || '_PEDAP' WHEN ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM')) THEN 'https://www.w3id.org/PeDia/resource/CGM%20Calibration%20Event/' || SUBSTR(sha1('SENCE' || '|' || 'DeviceCGM' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'CGM Calibration Event'), 1, 16) || '_SENCE' ELSE NULL END AS subject_uri,
        COALESCE(try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%d%b%Y:%H:%M:%S.%f'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%d%b%Y:%H:%M:%S'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%Y-%m-%d %H:%M:%S.%f'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%Y-%m-%d %H:%M:%S'),TRY_CAST(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS TIMESTAMP)) AS cgmCalibrationDateTime,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM')) THEN CASE WHEN (CASE WHEN LOWER(NULLIF(regexp_replace(CAST(c."IsCalibration" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) IN ('true','yes','y','1','1.0') THEN TRUE WHEN LOWER(NULLIF(regexp_replace(CAST(c."IsCalibration" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) IN ('false','no','n','0','0.0') THEN FALSE ELSE NULL END) IS TRUE THEN TRUE ELSE NULL END ELSE NULL END AS cgmCalibrationIsCalibration,
        CASE WHEN ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM')) THEN CASE WHEN LOWER(NULLIF(regexp_replace(CAST(c."RecordType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) = 'calibration' THEN 'Calibration' ELSE NULL END ELSE NULL END AS cgmCalibrationRecordType,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCalibration')) THEN CASE WHEN TRY_CAST(NULLIF(regexp_replace(CAST(c."CalibrationValue" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) IS NOT NULL AND TRY_CAST(NULLIF(regexp_replace(CAST(c."CalibrationValue" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) = TRUNC(TRY_CAST(NULLIF(regexp_replace(CAST(c."CalibrationValue" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE)) THEN TRY_CAST(TRY_CAST(NULLIF(regexp_replace(CAST(c."CalibrationValue" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) AS BIGINT) ELSE NULL END ELSE NULL END AS cgmCalibrationValue
    FROM CANONICAL."CGM_Readings" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCalibration') AND (TRUE))
        OR ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM') AND ((CASE WHEN LOWER(NULLIF(regexp_replace(CAST(c."IsCalibration" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) IN ('true','yes','y','1','1.0') THEN TRUE WHEN LOWER(NULLIF(regexp_replace(CAST(c."IsCalibration" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) IN ('false','no','n','0','0.0') THEN FALSE ELSE NULL END) IS TRUE))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM') AND (LOWER(NULLIF(regexp_replace(CAST(c."RecordType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) = 'calibration'))
) AS x
WHERE x.subject_uri IS NOT NULL AND (TRUE);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_device_uploads AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        'https://www.w3id.org/PeDia/resource/Device%20Data%20Upload/' || SUBSTR(sha1('SENCE' || '|' || 'DeviceUploads' || '|' || NULLIF(regexp_replace(CAST(c."ParentNDeviceUploadsID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') || '|' || 'Device Data Upload'), 1, 16) || '/upload-context_SENCE' AS subject_uri,
        CASE WHEN TRY_CAST(NULLIF(regexp_replace(CAST(c."ParentNDeviceUploadsID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) IS NOT NULL AND TRY_CAST(NULLIF(regexp_replace(CAST(c."ParentNDeviceUploadsID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) = TRUNC(TRY_CAST(NULLIF(regexp_replace(CAST(c."ParentNDeviceUploadsID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE)) THEN TRY_CAST(TRY_CAST(NULLIF(regexp_replace(CAST(c."ParentNDeviceUploadsID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) AS BIGINT) ELSE NULL END AS deviceDataUploadId
    FROM CANONICAL."CGM_Readings" AS c
    WHERE ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.deviceDataUploadId IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_measurements AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM')) THEN 'https://www.w3id.org/PeDia/resource/CGM%20Glucose%20Value%20Reading/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPDexcomClarityCGM' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'CGM Glucose Value Reading'), 1, 16) || '_PEDAP' WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM')) THEN 'https://www.w3id.org/PeDia/resource/CGM%20Glucose%20Value%20Reading/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPOtherCGM' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'CGM Glucose Value Reading'), 1, 16) || '_PEDAP' WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemCGMDATAGXB')) THEN 'https://www.w3id.org/PeDia/resource/CGM%20Glucose%20Value%20Reading/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPTandemCGMDATAGXB' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'CGM Glucose Value Reading'), 1, 16) || '_PEDAP' WHEN ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM')) THEN 'https://www.w3id.org/PeDia/resource/CGM%20Glucose%20Value%20Reading/' || SUBSTR(sha1('SENCE' || '|' || 'DeviceCGM' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'CGM Glucose Value Reading'), 1, 16) || '_SENCE' WHEN ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext')) THEN 'https://www.w3id.org/PeDia/resource/CGM%20Glucose%20Value%20Reading/' || SUBSTR(sha1('SENCE' || '|' || 'cgmAnalysis Ext' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'CGM Glucose Value Reading'), 1, 16) || '_SENCE' WHEN ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT')) THEN 'https://www.w3id.org/PeDia/resource/CGM%20Glucose%20Value%20Reading/' || SUBSTR(sha1('SENCE' || '|' || 'cgmAnalysis RCT' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'CGM Glucose Value Reading'), 1, 16) || '_SENCE' ELSE NULL END AS subject_uri,
        COALESCE(try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%d%b%Y:%H:%M:%S.%f'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%d%b%Y:%H:%M:%S'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%Y-%m-%d %H:%M:%S.%f'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%Y-%m-%d %H:%M:%S'),TRY_CAST(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS TIMESTAMP)) AS cgmDateTime,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM')) THEN NULLIF(regexp_replace(CAST(c."EventSubType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') ELSE NULL END AS cgmEventSubType,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM')) THEN CASE WHEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 1) ELSE NULL END IN ('<', '<=', '>', '>=') THEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 1) ELSE NULL END ELSE NULL END WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM')) THEN CASE WHEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 1) ELSE NULL END IN ('<', '<=', '>', '>=') THEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 1) ELSE NULL END ELSE NULL END WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemCGMDATAGXB')) THEN CASE WHEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 1) ELSE NULL END IN ('<', '<=', '>', '>=') THEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 1) ELSE NULL END ELSE NULL END WHEN ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM') OR (c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') OR (c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT')) THEN CASE WHEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 1) ELSE NULL END IN ('<', '<=', '>', '>=') THEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 1) ELSE NULL END ELSE NULL END ELSE NULL END AS cgmGlucoseComparator,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM')) THEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN TRY_CAST(regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 2) AS DECIMAL(38,18)) ELSE NULL END WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM')) THEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN TRY_CAST(regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 2) AS DECIMAL(38,18)) ELSE NULL END WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemCGMDATAGXB')) THEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN TRY_CAST(regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 2) AS DECIMAL(38,18)) ELSE NULL END WHEN ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM') OR (c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') OR (c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT')) THEN CASE WHEN regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN TRY_CAST(regexp_extract(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*', 2) AS DECIMAL(38,18)) ELSE NULL END ELSE NULL END AS cgmGlucoseThreshold,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM')) THEN CASE WHEN NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') IS NOT NULL AND NOT regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN TRY_CAST(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) ELSE NULL END WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM')) THEN CASE WHEN NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') IS NOT NULL AND NOT regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN TRY_CAST(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) ELSE NULL END WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemCGMDATAGXB')) THEN CASE WHEN NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') IS NOT NULL AND NOT regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN TRY_CAST(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) ELSE NULL END WHEN ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM') OR (c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') OR (c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT')) THEN CASE WHEN NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') IS NOT NULL AND NOT regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') THEN TRY_CAST(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) ELSE NULL END ELSE NULL END AS cgmGlucoseValue,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemCGMDATAGXB')) THEN CASE WHEN TRY_CAST(NULLIF(regexp_replace(CAST(c."HighLowIndicator" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) IS NOT NULL AND TRY_CAST(NULLIF(regexp_replace(CAST(c."HighLowIndicator" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) = TRUNC(TRY_CAST(NULLIF(regexp_replace(CAST(c."HighLowIndicator" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE)) THEN TRY_CAST(TRY_CAST(NULLIF(regexp_replace(CAST(c."HighLowIndicator" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) AS BIGINT) ELSE NULL END ELSE NULL END AS cgmHighLowIndicator,
        CASE WHEN ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') OR (c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT')) THEN CASE WHEN LOWER(NULLIF(regexp_replace(CAST(c."nightFlg" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) IN ('true','yes','y','1','1.0') THEN TRUE WHEN LOWER(NULLIF(regexp_replace(CAST(c."nightFlg" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) IN ('false','no','n','0','0.0') THEN FALSE ELSE NULL END ELSE NULL END AS cgmNightFlag,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM')) THEN CASE WHEN TRY_CAST(NULLIF(regexp_replace(CAST(c."TransmitterTime" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) IS NOT NULL AND TRY_CAST(NULLIF(regexp_replace(CAST(c."TransmitterTime" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) = TRUNC(TRY_CAST(NULLIF(regexp_replace(CAST(c."TransmitterTime" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE)) THEN TRY_CAST(TRY_CAST(NULLIF(regexp_replace(CAST(c."TransmitterTime" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) AS BIGINT) ELSE NULL END ELSE NULL END AS cgmTransmitterTime
    FROM CANONICAL."CGM_Readings" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM') AND ((TRY_CAST(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) IS NOT NULL OR regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') OR UPPER(NULLIF(regexp_replace(CAST(c."EventSubType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) IN ('HIGH','LOW'))))
        OR ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM') AND ((CASE WHEN LOWER(NULLIF(regexp_replace(CAST(c."IsCalibration" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) IN ('true','yes','y','1','1.0') THEN TRUE WHEN LOWER(NULLIF(regexp_replace(CAST(c."IsCalibration" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) IN ('false','no','n','0','0.0') THEN FALSE ELSE NULL END) IS FALSE AND (TRY_CAST(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) IS NOT NULL OR regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*'))))
        OR ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemCGMDATAGXB') AND ((TRY_CAST(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) IS NOT NULL OR regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*') OR CASE WHEN TRY_CAST(NULLIF(regexp_replace(CAST(c."HighLowIndicator" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) IS NOT NULL AND TRY_CAST(NULLIF(regexp_replace(CAST(c."HighLowIndicator" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) = TRUNC(TRY_CAST(NULLIF(regexp_replace(CAST(c."HighLowIndicator" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE)) THEN TRY_CAST(TRY_CAST(NULLIF(regexp_replace(CAST(c."HighLowIndicator" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DOUBLE) AS BIGINT) ELSE NULL END IN (0,1,2))))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM') AND (LOWER(NULLIF(regexp_replace(CAST(c."RecordType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '')) = 'cgm'))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') AND ((TRY_CAST(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) IS NOT NULL OR regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*'))))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT') AND ((TRY_CAST(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS DECIMAL(38,18)) IS NOT NULL OR regexp_full_match(NULLIF(regexp_replace(CAST(c."CGM_Value" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*'))))
) AS x
WHERE x.subject_uri IS NOT NULL AND (TRUE);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_participant_rows AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM') OR (c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCalibration') OR (c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM') OR (c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemCGMDATAGXB')) THEN 'https://www.w3id.org/PeDia/resource/Participant/' || url_encode(NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') || '_PEDAP') WHEN ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM') OR (c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') OR (c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT')) THEN 'https://www.w3id.org/PeDia/resource/Participant/' || url_encode(NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') || '_SENCE') ELSE NULL END AS subject_uri,
        NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') || '_' || UPPER(TRIM(c.dataset)) AS participantId,
        NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS sourceParticipantId
    FROM CANONICAL."CGM_Readings" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM') AND (TRUE))
        OR ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCalibration') AND (TRUE))
        OR ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM') AND (TRUE))
        OR ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemCGMDATAGXB') AND (TRUE))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM') AND (TRUE))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') AND (TRUE))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.participantId IS NOT NULL OR x.sourceParticipantId IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_source_systems AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM')) THEN 'https://www.w3id.org/PeDia/resource/Data%20Source%20System/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPDexcomClarityCGM' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Data Source System'), 1, 16) || '_PEDAP' WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCalibration')) THEN 'https://www.w3id.org/PeDia/resource/Data%20Source%20System/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPDexcomClarityCalibration' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Data Source System'), 1, 16) || '_PEDAP' WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM')) THEN 'https://www.w3id.org/PeDia/resource/Data%20Source%20System/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPOtherCGM' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Data Source System'), 1, 16) || '_PEDAP' WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemCGMDATAGXB')) THEN 'https://www.w3id.org/PeDia/resource/Data%20Source%20System/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPTandemCGMDATAGXB' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Data Source System'), 1, 16) || '_PEDAP' WHEN ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM')) THEN 'https://www.w3id.org/PeDia/resource/Data%20Source%20System/' || SUBSTR(sha1('SENCE' || '|' || 'DeviceCGM' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Data Source System'), 1, 16) || '_SENCE' WHEN ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext')) THEN 'https://www.w3id.org/PeDia/resource/Data%20Source%20System/' || SUBSTR(sha1('SENCE' || '|' || 'cgmAnalysis Ext' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Data Source System'), 1, 16) || '_SENCE' WHEN ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT')) THEN 'https://www.w3id.org/PeDia/resource/Data%20Source%20System/' || SUBSTR(sha1('SENCE' || '|' || 'cgmAnalysis RCT' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Data Source System'), 1, 16) || '_SENCE' ELSE NULL END AS subject_uri,
        CASE WHEN ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM') OR (c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCalibration')) THEN NULLIF(regexp_replace(CAST(c."SourceDeviceID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') ELSE NULL END AS dataSourceDeviceId,
        NULLIF(regexp_replace(CAST(c."Data_Source_System" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS dataSourceSystemName
    FROM CANONICAL."CGM_Readings" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCGM') AND (TRUE))
        OR ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPDexcomClarityCalibration') AND (TRUE))
        OR ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPOtherCGM') AND (TRUE))
        OR ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemCGMDATAGXB') AND (TRUE))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'DeviceCGM') AND (TRUE))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') AND (TRUE))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.dataSourceDeviceId IS NOT NULL OR x.dataSourceSystemName IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_study_periods AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        CASE WHEN ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext')) THEN 'https://www.w3id.org/PeDia/resource/Study%20Period/' || SUBSTR(sha1('SENCE' || '|' || 'cgmAnalysis Ext' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Study Period'), 1, 16) || '_SENCE' WHEN ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT')) THEN 'https://www.w3id.org/PeDia/resource/Study%20Period/' || SUBSTR(sha1('SENCE' || '|' || 'cgmAnalysis RCT' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Study Period'), 1, 16) || '_SENCE' ELSE NULL END AS subject_uri,
        CASE WHEN ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT')) THEN CASE WHEN NULLIF(TRIM(regexp_replace(NULLIF(regexp_replace(CAST(c."period" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '^[0-9]+\s*(\)|-)\s*', '')), '') = 'Baseline' THEN 'https://www.w3id.org/PeDia#StudyPeriodCategoryBaseline' WHEN NULLIF(TRIM(regexp_replace(NULLIF(regexp_replace(CAST(c."period" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '^[0-9]+\s*(\)|-)\s*', '')), '') = 'Follow-up (0-26 week)' THEN 'https://www.w3id.org/PeDia#StudyPeriodCategoryFollowUp026Week' ELSE NULL END ELSE NULL END AS hasStudyPeriodCategory,
        NULLIF(regexp_replace(CAST(c."Study_Phase" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS studyPhase
    FROM CANONICAL."CGM_Readings" AS c
    WHERE ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') AND (TRUE))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.hasStudyPeriodCategory IS NOT NULL OR x.studyPhase IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_study_visits AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        cw.visit_uri AS subject_uri,
        NULLIF(regexp_replace(CAST(c."visit" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS studyVisitName
    FROM CANONICAL."CGM_Readings" AS c
    LEFT JOIN pedia_visit_crosswalk cw ON cw.dataset = c.dataset AND cw.ptid = NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AND cw.visit_label = LOWER(TRIM(regexp_replace(NULLIF(regexp_replace(CAST(c."visit" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '\s+', ' ', 'g')))
    WHERE ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') AND (TRUE))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.studyVisitName IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_treatment_arms AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        CASE WHEN ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext')) THEN 'https://www.w3id.org/PeDia/resource/Treatment%20Arm/' || SUBSTR(sha1('SENCE' || '|' || 'cgmAnalysis Ext' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Treatment Arm'), 1, 16) || '_SENCE' WHEN ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT')) THEN 'https://www.w3id.org/PeDia/resource/Treatment%20Arm/' || SUBSTR(sha1('SENCE' || '|' || 'cgmAnalysis RCT' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Treatment Arm'), 1, 16) || '_SENCE' ELSE NULL END AS subject_uri,
        CASE WHEN NULLIF(regexp_replace(CAST(c."TrtGroup" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'BGM' THEN 'https://www.w3id.org/PeDia#TreatmentArmCategoryBGM' WHEN NULLIF(regexp_replace(CAST(c."TrtGroup" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'CGM + FBI' THEN 'https://www.w3id.org/PeDia#TreatmentArmCategoryCGMPlusFBI' WHEN NULLIF(regexp_replace(CAST(c."TrtGroup" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'CLC' THEN 'https://www.w3id.org/PeDia#TreatmentArmCategoryCLC' WHEN NULLIF(regexp_replace(CAST(c."TrtGroup" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'SC' THEN 'https://www.w3id.org/PeDia#TreatmentArmCategorySC' WHEN NULLIF(regexp_replace(CAST(c."TrtGroup" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'Standard CGM' THEN 'https://www.w3id.org/PeDia#TreatmentArmCategoryStandardCGM' ELSE NULL END AS hasTreatmentArmCategory
    FROM CANONICAL."CGM_Readings" AS c
    WHERE ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis Ext') AND (TRUE))
        OR ((c.dataset = 'SENCE' AND c.source_table = 'cgmAnalysis RCT') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.hasTreatmentArmCategory IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.mode_changes AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        'https://www.w3id.org/PeDia/resource/Pump%20Mode%20Change/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPTandemUSERMODECHANGE' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Pump Mode Change'), 1, 16) || '_PEDAP' AS subject_uri,
        CASE WHEN NULLIF(regexp_replace(CAST(c."CurrentMode" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'Exercise' THEN 'https://www.w3id.org/PeDia#PumpModeExercise' WHEN NULLIF(regexp_replace(CAST(c."CurrentMode" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'Normal' THEN 'https://www.w3id.org/PeDia#PumpModeNormal' WHEN NULLIF(regexp_replace(CAST(c."CurrentMode" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'Sleep' THEN 'https://www.w3id.org/PeDia#PumpModeSleep' ELSE NULL END AS hasPumpCurrentMode,
        CASE WHEN NULLIF(regexp_replace(CAST(c."PreviousMode" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'Exercise' THEN 'https://www.w3id.org/PeDia#PumpModeExercise' WHEN NULLIF(regexp_replace(CAST(c."PreviousMode" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'Normal' THEN 'https://www.w3id.org/PeDia#PumpModeNormal' WHEN NULLIF(regexp_replace(CAST(c."PreviousMode" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') = 'Sleep' THEN 'https://www.w3id.org/PeDia#PumpModeSleep' ELSE NULL END AS hasPumpPreviousMode,
        COALESCE(try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%d%b%Y:%H:%M:%S.%f'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%d%b%Y:%H:%M:%S'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%Y-%m-%d %H:%M:%S.%f'),try_strptime(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), '%Y-%m-%d %H:%M:%S'),TRY_CAST(NULLIF(regexp_replace(CAST(c."DeviceDtTm" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS TIMESTAMP)) AS pumpModeChangeDateTime
    FROM CANONICAL."UserModeChange" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemUSERMODECHANGE') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.hasPumpCurrentMode IS NOT NULL OR x.hasPumpPreviousMode IS NOT NULL OR x.pumpModeChangeDateTime IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.mode_participant_rows AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        'https://www.w3id.org/PeDia/resource/Participant/' || url_encode(NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') || '_PEDAP') AS subject_uri,
        NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') || '_' || UPPER(TRIM(c.dataset)) AS participantId,
        NULLIF(regexp_replace(CAST(c."PtID" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS sourceParticipantId
    FROM CANONICAL."UserModeChange" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemUSERMODECHANGE') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.participantId IS NOT NULL OR x.sourceParticipantId IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.mode_pump_specifications AS
SELECT *
FROM (
    SELECT
        c.dataset,
        c.source_table,
        c.source_row_index,
        'https://www.w3id.org/PeDia/resource/Insulin%20Pump%20Device%20Specification/' || SUBSTR(sha1('PEDAP' || '|' || 'PEDAPTandemUSERMODECHANGE' || '|' || COALESCE(NULLIF(regexp_replace(CAST(c."RecID" AS VARCHAR), '^\s+|\s+$', '', 'g'), ''), CAST(c.source_row_index AS VARCHAR)) || '|' || 'Insulin Pump Device Specification'), 1, 16) || '_PEDAP' AS subject_uri,
        NULLIF(regexp_replace(CAST(c."DeviceType" AS VARCHAR), '^\s+|\s+$', '', 'g'), '') AS insulinPumpDeviceType
    FROM CANONICAL."UserModeChange" AS c
    WHERE ((c.dataset = 'PEDAP' AND c.source_table = 'PEDAPTandemUSERMODECHANGE') AND (TRUE))
) AS x
WHERE x.subject_uri IS NOT NULL AND (x.insulinPumpDeviceType IS NOT NULL);
""",
    r"""
CREATE OR REPLACE VIEW montoflow.basal_rel_describesusagehistoryofparticipantforinsulinpump_pump_specifications_participant_rows AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.basal_pump_specifications AS s
JOIN montoflow.basal_participant_rows AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPTandemBASALRATECHG'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.basal_rel_isadministeredtoparticipant_rate_changes_participant_rows AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.basal_rate_changes AS s
JOIN montoflow.basal_participant_rows AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPTandemBASALRATECHG'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.bolus_rel_describesusagehistoryofparticipantforinsulinpump_pump_specifications_participant_rows AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.bolus_pump_specifications AS s
JOIN montoflow.bolus_participant_rows AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPTandemBolusDelivered'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.bolus_rel_isadministeredtoparticipant_deliveries_participant_rows AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.bolus_deliveries AS s
JOIN montoflow.bolus_participant_rows AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPTandemBolusDelivered'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_belongstotreatmentarmforcgm_measurements_treatment_arms AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_measurements AS s
JOIN montoflow.cgm_treatment_arms AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis Ext') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis RCT'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_definesanalysiscontextforcgmmeasurement_treatment_arms_measurements AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_treatment_arms AS s
JOIN montoflow.cgm_measurements AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis Ext') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis RCT'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_isassociatedwithparticipantforcgm_measurements_participant_rows AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_measurements AS s
JOIN montoflow.cgm_participant_rows AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPDexcomClarityCGM') OR (s.dataset = 'PEDAP' AND s.source_table = 'PEDAPOtherCGM') OR (s.dataset = 'PEDAP' AND s.source_table = 'PEDAPTandemCGMDATAGXB') OR (s.dataset = 'SENCE' AND s.source_table = 'DeviceCGM') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis Ext') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis RCT'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_isassociatedwithtreatmentarm_study_periods_treatment_arms AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_study_periods AS s
JOIN montoflow.cgm_treatment_arms AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis Ext') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis RCT'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_iscalibrationrecordedforparticipant_calibration_events_participant_rows AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_calibration_events AS s
JOIN montoflow.cgm_participant_rows AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPDexcomClarityCalibration') OR (s.dataset = 'PEDAP' AND s.source_table = 'PEDAPOtherCGM') OR (s.dataset = 'SENCE' AND s.source_table = 'DeviceCGM'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_isobtainedfromparticipantforglucose_measurements_participant_rows AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_measurements AS s
JOIN montoflow.cgm_participant_rows AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPDexcomClarityCGM') OR (s.dataset = 'PEDAP' AND s.source_table = 'PEDAPOtherCGM') OR (s.dataset = 'PEDAP' AND s.source_table = 'PEDAPTandemCGMDATAGXB') OR (s.dataset = 'SENCE' AND s.source_table = 'DeviceCGM') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis Ext') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis RCT'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_ispartofdevicedatauploadforcgm_measurements_device_uploads AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_measurements AS s
JOIN montoflow.cgm_device_uploads AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'SENCE' AND s.source_table = 'DeviceCGM'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_isrecordedinstudyperiodforcgm_measurements_study_periods AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_measurements AS s
JOIN montoflow.cgm_study_periods AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis Ext') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis RCT'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_occursduringvisitforcgm_measurements_study_visits AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_measurements AS s
JOIN montoflow.cgm_study_visits AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis Ext') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis RCT'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_originatesfromdatasourcesystemforcgm_measurements_source_systems AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_measurements AS s
JOIN montoflow.cgm_source_systems AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPDexcomClarityCGM') OR (s.dataset = 'PEDAP' AND s.source_table = 'PEDAPOtherCGM') OR (s.dataset = 'PEDAP' AND s.source_table = 'PEDAPTandemCGMDATAGXB') OR (s.dataset = 'SENCE' AND s.source_table = 'DeviceCGM') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis Ext') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis RCT'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_originatesfromsystem_device_uploads_source_systems AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_device_uploads AS s
JOIN montoflow.cgm_source_systems AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'SENCE' AND s.source_table = 'DeviceCGM'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.cgm_rel_undergoesclinicalmeasurement_participant_rows_measurements AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.cgm_participant_rows AS s
JOIN montoflow.cgm_measurements AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPDexcomClarityCGM') OR (s.dataset = 'PEDAP' AND s.source_table = 'PEDAPOtherCGM') OR (s.dataset = 'PEDAP' AND s.source_table = 'PEDAPTandemCGMDATAGXB') OR (s.dataset = 'SENCE' AND s.source_table = 'DeviceCGM') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis Ext') OR (s.dataset = 'SENCE' AND s.source_table = 'cgmAnalysis RCT'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.mode_rel_describesusagehistoryofparticipantforinsulinpump_pump_specifications_participant_rows AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.mode_pump_specifications AS s
JOIN montoflow.mode_participant_rows AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPTandemUSERMODECHANGE'));
""",
    r"""
CREATE OR REPLACE VIEW montoflow.mode_rel_performedbyparticipantforpumpmode_changes_participant_rows AS
SELECT DISTINCT s.dataset, s.source_table, s.source_row_index,
       s.subject_uri AS source_uri, t.subject_uri AS target_uri
FROM montoflow.mode_changes AS s
JOIN montoflow.mode_participant_rows AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri
  AND ((s.dataset = 'PEDAP' AND s.source_table = 'PEDAPTandemUSERMODECHANGE'));
""",
)


def create_semantic_views(con):
    """Install the fixed entity/relationship views, without metadata or RDF."""
    con.execute("CREATE SCHEMA IF NOT EXISTS montoflow")
    # The existing crosswalk is required only for analytical study-visit links.
    # Preserve it; if absent, unresolved visits remain unasserted.
    con.execute("""CREATE TABLE IF NOT EXISTS pedia_visit_crosswalk (
        dataset VARCHAR, ptid VARCHAR, visit_label VARCHAR,
        parent_login_visit_id VARCHAR, visit_uri VARCHAR
    )""")
    for name in OBSOLETE_GENERATED_VIEWS:
        con.execute(f'DROP VIEW IF EXISTS montoflow."{name}"')
    for ddl in FIXED_SEMANTIC_SQL:
        con.execute(ddl)


def prepare_montoflow_dynamic(
    con,
    excel_file="pedia_montoflow_dynamic/Property_Matrix/Ontop_Property_Matrix.xlsx",
    output_dir="pedia_montoflow_dynamic/data/owl",
):
    # Original MontoFlow: Excel worksheets -> semicolon CSV files.
    sheets = pd.read_excel(excel_file, sheet_name=None, dtype=str)
    if "Participant" not in sheets:
        raise ValueError("Missing Participant worksheet in metadata matrix")
    if not {"Individual", "rdf:type"} <= set(sheets["Participant"].columns):
        raise ValueError("Participant worksheet requires Individual and rdf:type")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    for sheet_name, df in sheets.items():
        csv_path = output_dir / f"{sheet_name}.csv"
        df.to_csv(csv_path, index=False, sep=";")
        print(f"Sheet '{sheet_name}' exported to '{csv_path}'")
    participant_csv = (output_dir / "Participant.csv").resolve().as_posix().replace("'", "''")
    con.execute("BEGIN TRANSACTION")
    try:
        create_semantic_views(con)
        con.execute(f"""
            CREATE OR REPLACE VIEW montoflow.participants AS
            SELECT "Individual" AS subject_uri,
                   "rdf:type" AS rdf__type,
                   regexp_extract("Individual", '_([^_]+)$', 1) AS dataset
            FROM read_csv_auto('{participant_csv}', DELIM=';', HEADER=TRUE, ALL_VARCHAR=TRUE)
        """)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    print("MontoFlow Dynamic semantic views created in schema montoflow.")


def test_cgm_semantics():
    """Execute a small isolated fixture against the actual fixed DuckDB SQL.

    This is optional and touches neither the user's DB nor the metadata files.
    Requires local duckdb. It deliberately tests missing/invalid mixed-record
    flags, preservation of numeric values, and explicit comparator parsing.
    """
    con = duckdb.connect(":memory:")
    try:
        con.execute("CREATE SCHEMA CANONICAL")
        con.execute("""CREATE TABLE CANONICAL.CGM_Readings (
            dataset VARCHAR, source_table VARCHAR, source_row_index BIGINT,
            "PtID" VARCHAR, "RecID" VARCHAR, "DeviceDtTm" VARCHAR,
            "CGM_Value" VARCHAR, "RecordType" VARCHAR, "IsCalibration" VARCHAR,
            "CalibrationValue" VARCHAR, "EventSubType" VARCHAR,
            "HighLowIndicator" VARCHAR, "TransmitterTime" VARCHAR,
            "nightFlg" VARCHAR, "ParentNDeviceUploadsID" VARCHAR,
            "Data_Source_System" VARCHAR, "SourceDeviceID" VARCHAR,
            "Study_Phase" VARCHAR, "period" VARCHAR, "TrtGroup" VARCHAR,
            "visit" VARCHAR
        )""")
        con.execute("""CREATE TABLE CANONICAL.BasalRateChange (
            dataset VARCHAR, source_table VARCHAR, source_row_index BIGINT,
            "PtID" VARCHAR, "RecID" VARCHAR, "DeviceDtTm" VARCHAR,
            "BasalRate" VARCHAR, "DeviceType" VARCHAR
        )""")
        con.execute("""CREATE TABLE CANONICAL.BolusDelivery (
            dataset VARCHAR, source_table VARCHAR, source_row_index BIGINT,
            "PtID" VARCHAR, "RecID" VARCHAR, "DeviceDtTm" VARCHAR,
            "BolusID" VARCHAR, "BolusAmount" VARCHAR, "CarbAmount" VARCHAR,
            "BolusType" VARCHAR, "Duration" VARCHAR, "ExtendedBolusPortion" VARCHAR,
            "DeviceType" VARCHAR
        )""")
        con.execute("""CREATE TABLE CANONICAL.UserModeChange (
            dataset VARCHAR, source_table VARCHAR, source_row_index BIGINT,
            "PtID" VARCHAR, "RecID" VARCHAR, "DeviceDtTm" VARCHAR,
            "CurrentMode" VARCHAR, "PreviousMode" VARCHAR, "DeviceType" VARCHAR
        )""")
        # (dataset, source, index, glucose, type, flag, calibration input, high/low)
        rows = [
            ("PEDAP", "PEDAPDexcomClarityCGM", 1, "39", None, None, None, None),
            ("PEDAP", "PEDAPDexcomClarityCGM", 2, "401", None, None, None, None),
            ("PEDAP", "PEDAPDexcomClarityCGM", 3, "100", None, None, None, None),
            ("PEDAP", "PEDAPDexcomClarityCalibration", 4, None, None, None, "100", None),
            ("PEDAP", "PEDAPOtherCGM", 5, "401", None, "No", None, None),
            ("PEDAP", "PEDAPOtherCGM", 6, "100", None, "Yes", None, None),
            ("PEDAP", "PEDAPOtherCGM", 7, "100", None, None, None, None),
            ("PEDAP", "PEDAPTandemCGMDATAGXB", 8, "0", None, None, None, "2"),
            ("PEDAP", "PEDAPTandemCGMDATAGXB", 9, "0", None, None, None, "1"),
            ("PEDAP", "PEDAPTandemCGMDATAGXB", 10, "0", None, None, None, None),
            ("SENCE", "DeviceCGM", 11, "39", "CGM", None, None, None),
            ("SENCE", "DeviceCGM", 12, "100", "Calibration", None, None, None),
            ("SENCE", "DeviceCGM", 13, "100", None, None, None, None),
            ("SENCE", "cgmAnalysis RCT", 14, "401", None, None, None, None),
            ("PEDAP", "PEDAPDexcomClarityCGM", 15, "<40", None, None, None, None),
            ("SENCE", "DeviceCGM", 16, "100", "Other", None, None, None),
            ("PEDAP", "PEDAPOtherCGM", 17, "100", None, "Unknown", None, None),
            ("PEDAP", "PEDAPDexcomClarityCalibration", 18, None, None, None, None, None),
            ("PEDAP", "PEDAPDexcomClarityCGM", 19, ">400", None, None, None, None),
            ("PEDAP", "PEDAPOtherCGM", 20, "<=35", None, "No", None, None),
            ("PEDAP", "PEDAPTandemCGMDATAGXB", 21, ">=410", None, None, None, "1"),
            ("PEDAP", "PEDAPDexcomClarityCGM", 22, "25", None, None, None, None),
            ("PEDAP", "PEDAPOtherCGM", 23, "450", None, "No", None, None),
        ]
        con.executemany("""INSERT INTO CANONICAL.CGM_Readings
            (dataset, source_table, source_row_index, CGM_Value, RecordType,
             IsCalibration, CalibrationValue, HighLowIndicator, PtID, RecID,
             DeviceDtTm, Data_Source_System, Study_Phase, period, TrtGroup, visit)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, '100', NULL, '2020-01-01 00:00:00',
                    'fixture', ?, ?, ?, ?)""",
            [row + (("RCT", "1) Baseline", "BGM", "6 week") if row[2] == 14
                    else ("not specified", None, None, None)) for row in rows])
        con.execute("""CREATE TABLE pedia_visit_crosswalk (
            dataset VARCHAR, ptid VARCHAR, visit_label VARCHAR,
            parent_login_visit_id VARCHAR, visit_uri VARCHAR
        )""")
        con.execute("""INSERT INTO pedia_visit_crosswalk VALUES
            ('SENCE', '100', '6 week', '500',
             'https://www.w3id.org/PeDia/resource/Study%20Visit/500_SENCE')""")
        create_semantic_views(con)
        reading_rows = con.execute("""SELECT source_row_index, cgmGlucoseValue,
            cgmGlucoseThreshold, cgmGlucoseComparator FROM montoflow.cgm_measurements
            ORDER BY source_row_index""").fetchall()
        actual = {i: (float(v) if v is not None else None,
                      float(t) if t is not None else None, c)
                  for i, v, t, c in reading_rows}
        expected = {1: (39, None, None), 2: (401, None, None), 3: (100, None, None),
                    5: (401, None, None), 8: (0, None, None), 9: (0, None, None),
                    10: (0, None, None), 11: (39, None, None),
                    14: (401, None, None), 15: (None, 40, '<'),
                    19: (None, 400, '>'), 20: (None, 35, '<='), 21: (None, 410, '>='),
                    22: (25, None, None), 23: (450, None, None)}
        if actual != expected:
            raise AssertionError(f"Unexpected reading semantics: {actual}")
        calibration_rows = con.execute("""SELECT source_row_index, cgmCalibrationValue,
            cgmCalibrationIsCalibration, cgmCalibrationRecordType, cgmCalibrationDateTime
            FROM montoflow.cgm_calibration_events ORDER BY source_row_index""").fetchall()
        observed = {i: (v, flag, rt) for i, v, flag, rt, dt in calibration_rows}
        expected_cal = {4: (100, None, None), 6: (None, True, None),
                        12: (None, None, 'Calibration'), 18: (None, None, None)}
        if observed != expected_cal or any(r[-1] is None for r in calibration_rows):
            raise AssertionError(f"Unexpected calibration semantics: {calibration_rows}")
        linked = con.execute("""SELECT source_row_index FROM
            montoflow.cgm_rel_iscalibrationrecordedforparticipant_calibration_events_participant_rows
            ORDER BY source_row_index""").fetchall()
        if linked != [(4,), (6,), (12,), (18,)]:
            raise AssertionError(f"Incorrect calibration participant links: {linked}")
        visit_links = con.execute("""SELECT source_row_index, target_uri FROM
            montoflow.cgm_rel_occursduringvisitforcgm_measurements_study_visits""").fetchall()
        if visit_links != [(14, 'https://www.w3id.org/PeDia/resource/Study%20Visit/500_SENCE')]:
            raise AssertionError(f"Incorrect analytical visit links: {visit_links}")
        absent = con.execute("""SELECT COUNT(*) FROM information_schema.views
            WHERE lower(table_schema) = 'montoflow' AND table_name IN (
                'cgm_fingerstick_measurements',
                'cgm_rel_attendsstudyvisit_participant_rows_study_visits',
                'cgm_rel_determinesparticipantfinalstatus_study_visits_participant_rows',
                'cgm_rel_assignstreatmentarm_study_visits_treatment_arms'
            )""").fetchone()[0]
        if absent:
            raise AssertionError("Obsolete unsupported views still exist")
        return {"fixture_rows": len(rows), "measurements": len(actual),
                "calibration_events": len(observed), "calibration_participant_links": len(linked),
                "analytical_visit_links": len(visit_links), "status": "PASS"}
    finally:
        con.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duckdb", default="pedia_time.duckdb")
    parser.add_argument("--matrix", default="pedia_montoflow_dynamic/Property_Matrix/Ontop_Property_Matrix.xlsx")
    parser.add_argument("--metadata-dir", default="pedia_montoflow_dynamic/data/owl")
    args = parser.parse_args()
    db_path = Path(args.duckdb)
    if not db_path.is_file():
        raise FileNotFoundError(db_path)
    con = duckdb.connect(str(db_path))
    try:
        prepare_montoflow_dynamic(con, args.matrix, args.metadata_dir)
    finally:
        con.close()
