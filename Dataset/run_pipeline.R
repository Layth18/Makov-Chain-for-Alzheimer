# ==============================================================================
# ADVANCED MARKOV CHAIN TRANSITION DATASET PIPELINE (ADNIMERGE2 COMPLIANT)
# ==============================================================================

# 1. SETUP & PATH RESOLUTION
OUTPUT_DIR <- "output"
if (!dir.exists(OUTPUT_DIR)) {
  dir.create(OUTPUT_DIR, recursive = TRUE)
}

possible_paths <- c(
  file.path("Stage", "Dataset", "data"),
  file.path("Dataset", "data"),
  "data"
)

DATA_DIR <- NULL
for (p in possible_paths) {
  if (dir.exists(p)) {
    DATA_DIR <- p
    break
  }
}

if (is.null(DATA_DIR)) stop("CRITICAL ERROR: Could not locate the 'Dataset/data/' directory.")

# 2. LIBRARIES & UTILITY FUNCTIONS
# List of required packages
required_packages <- c("dplyr", "tidyr", "msm")

# Install missing packages
new_packages <- required_packages[!(required_packages %in% installed.packages()[,"Package"])]
if(length(new_packages)) install.packages(new_packages)

# Load libraries
suppressPackageStartupMessages({ 
  library(dplyr)
  library(tidyr)
  library(msm)   # Added for continuous-time modeling
})

load_table_flexible <- function(base_name, target_dir) {
  paths_to_try <- c(
    file.path(target_dir, paste0(base_name, ".csv")),
    file.path(target_dir, paste0(base_name, ".CSV")),
    file.path(target_dir, paste0(base_name, ".rda")),
    file.path(target_dir, paste0(base_name, ".RDA"))
  )
  
  for (p in paths_to_try) {
    if (file.exists(p)) {
      if (grepl("\\.csv$|\\.CSV$", p)) {
        return(read.csv(p, stringsAsFactors = FALSE))
      } else {
        temp_env <- new.env()
        suppressWarnings(load(p, envir = temp_env))
        objs <- ls(temp_env)
        if (length(objs) > 0) return(get(objs[1], envir = temp_env))
      }
    }
  }
  return(NULL)
}

ensure_rid <- function(df) {
  if (is.null(df)) return(NULL)
  names(df) <- toupper(names(df)) 
  
  if ("PTID" %in% names(df)) {
    df$RID_CLEAN <- as.numeric(sub(".*_S_", "", as.character(df$PTID)))
  } else if ("USUBJID" %in% names(df)) {
    df$RID_CLEAN <- as.numeric(sub(".*_S_", "", as.character(df$USUBJID)))
  } else if ("SUBJECT" %in% names(df)) {
    df$RID_CLEAN <- as.numeric(sub(".*_S_", "", as.character(df$SUBJECT)))
  } else if ("RID" %in% names(df)) {
    clean_str <- gsub("[^0-9]", "", as.character(df$RID))
    df$RID_CLEAN <- as.numeric(clean_str)
  } else {
    df$RID_CLEAN <- NA_real_
  }
  
  df$RID <- df$RID_CLEAN
  return(df)
}

get_viscode <- function(df) {
  names(df) <- toupper(names(df))
  if ("VISCODE2" %in% names(df) && any(!is.na(df$VISCODE2) & df$VISCODE2 != "")) {
    return(as.character(df$VISCODE2))
  } else if ("VISCODE" %in% names(df)) {
    return(as.character(df$VISCODE))
  } else {
    return(rep(NA_character_, nrow(df)))
  }
}

parse_viscode_to_month <- function(viscode) {
  suppressWarnings({
    v <- tolower(trimws(as.character(viscode)))
    case_when(
      v %in% c("bl", "sc", "m00", "v01", "v02", "v03", "baseline", "screening", "0") ~ 0,
      grepl("^m[0-9]+$", v) ~ as.numeric(sub("^m", "", v)),
      grepl("^month\\s*[0-9]+$", v) ~ as.numeric(sub("^month\\s*", "", v)),
      grepl("^v[0-9]+$", v) ~ as.numeric(sub("^v", "", v)),
      !is.na(as.numeric(v)) ~ as.numeric(v),
      TRUE ~ NA_real_
    )
  })
}

# 3. LOAD RAW TABLES
message("--> Loading ADNIMERGE2 Raw Datasets...")
dxsum_raw   <- load_table_flexible("DXSUM", DATA_DIR) %>% ensure_rid()
adsl_raw    <- load_table_flexible("ADSL", DATA_DIR) %>% ensure_rid()
ptdemo_raw  <- load_table_flexible("PTDEMOG", DATA_DIR) %>% ensure_rid()
mmse_raw    <- load_table_flexible("MMSE", DATA_DIR) %>% ensure_rid()
cdr_raw     <- load_table_flexible("CDR", DATA_DIR) %>% ensure_rid()
faq_raw     <- load_table_flexible("FAQ", DATA_DIR) %>% ensure_rid()
fsx_raw     <- load_table_flexible("UCSFFSX", DATA_DIR) %>% ensure_rid()

if(is.null(dxsum_raw)) stop("CRITICAL ERROR: Could not find DXSUM.")

# 4. EXTRACT DIAGNOSES
df_dx <- dxsum_raw %>%
  filter(!is.na(RID)) %>%
  mutate(
    RAW_VIS = get_viscode(.), 
    V_MONTH = parse_viscode_to_month(RAW_VIS)
  ) %>%
  filter(!is.na(V_MONTH))

if ("DX" %in% names(df_dx)) {
  df_dx$DX_RAW <- as.character(df_dx$DX)
} else if ("DIAGNOSIS" %in% names(df_dx)) {
  df_dx <- df_dx %>% mutate(
    DX_RAW = case_when(
      DIAGNOSIS == 1 ~ "CN", 
      DIAGNOSIS == 2 ~ "MCI", 
      DIAGNOSIS == 3 ~ "AD", 
      TRUE ~ as.character(DIAGNOSIS)
    )
  )
} else if ("DXCHANGE" %in% names(df_dx)) {
  df_dx <- df_dx %>% mutate(
    DX_RAW = case_when(
      DXCHANGE %in% c(1, 7, 9) ~ "CN", 
      DXCHANGE %in% c(2, 4, 8) ~ "MCI", 
      DXCHANGE %in% c(3, 5, 6) ~ "AD", 
      TRUE ~ NA_character_
    )
  )
}

df_dx_clean <- df_dx %>%
  mutate(DX = case_when(
    grepl("CN|NL|Normal|Control|Cognitively", DX_RAW, ignore.case = TRUE) ~ "CN",
    grepl("MCI|LMCI|EMCI", DX_RAW, ignore.case = TRUE)                    ~ "MCI",
    grepl("DEM|Dementia|AD|Alzheimer", DX_RAW, ignore.case = TRUE)        ~ "AD",
    TRUE ~ NA_character_
  )) %>%
  filter(!is.na(DX)) %>% 
  select(RID, V_MONTH, DX) %>% 
  distinct(RID, V_MONTH, .keep_all = TRUE)

# 5. EXTRACT DEMOGRAPHICS (SEX/PTGENDER)
df_demo <- data.frame(RID = unique(df_dx_clean$RID))

extract_demo_cols <- function(df, target_cols) {
  if (is.null(df)) return(data.frame(RID = numeric()))
  cols_present <- intersect(target_cols, names(df))
  if (length(cols_present) > 0) {
    return(df %>% select(RID, all_of(cols_present)) %>% filter(!is.na(RID)) %>% distinct(RID, .keep_all = TRUE))
  }
  return(data.frame(RID = numeric()))
}

demo_adsl   <- extract_demo_cols(adsl_raw, c("PTGENDER", "SEX"))
demo_ptdemo <- extract_demo_cols(ptdemo_raw, c("PTGENDER", "SEX"))

df_demo <- df_demo %>%
  left_join(demo_adsl, by = "RID", suffix = c("", "_adsl")) %>%
  left_join(demo_ptdemo, by = "RID", suffix = c("", "_ptdemo"))

# Combine GENDER
gender_col <- coalesce(
  if("PTGENDER" %in% names(df_demo)) as.character(df_demo$PTGENDER) else NULL,
  if("SEX" %in% names(df_demo)) as.character(df_demo$SEX) else NULL,
  if("PTGENDER_ptdemo" %in% names(df_demo)) as.character(df_demo$PTGENDER_ptdemo) else NULL
)
df_demo$PTGENDER <- ifelse(grepl("Female|F|2", gender_col, ignore.case = TRUE), "Female", "Male")

df_demo <- df_demo %>% select(any_of(c("RID", "PTGENDER")))

# 6. EXTRACT CLINICAL & IMAGING COVARIATES
df_mmse <- if (!is.null(mmse_raw)) {
  mmse_raw %>% 
    mutate(
      V_MONTH = parse_viscode_to_month(get_viscode(.)), 
      MMSE = coalesce(!!!select(., any_of(c("MMSCORE", "MMSE"))))
    ) %>% 
    filter(!is.na(V_MONTH) & !is.na(MMSE)) %>% select(RID, V_MONTH, MMSE) %>% distinct(RID, V_MONTH, .keep_all = TRUE)
} else { data.frame(RID = numeric(), V_MONTH = numeric(), MMSE = numeric()) }

df_cdr <- if (!is.null(cdr_raw)) {
  cdr_raw %>% 
    mutate(
      V_MONTH = parse_viscode_to_month(get_viscode(.)), 
      CDRSB = coalesce(!!!select(., any_of(c("CDRSB", "CDGLOBAL"))))
    ) %>% 
    filter(!is.na(V_MONTH) & !is.na(CDRSB)) %>% select(RID, V_MONTH, CDRSB) %>% distinct(RID, V_MONTH, .keep_all = TRUE)
} else { data.frame(RID = numeric(), V_MONTH = numeric(), CDRSB = numeric()) }

df_faq <- if (!is.null(faq_raw)) {
  faq_raw %>% 
    mutate(
      V_MONTH = parse_viscode_to_month(get_viscode(.)), 
      FAQ = coalesce(!!!select(., any_of(c("FAQTOTAL", "FAQ"))))
    ) %>% 
    filter(!is.na(V_MONTH) & !is.na(FAQ)) %>% select(RID, V_MONTH, FAQ) %>% distinct(RID, V_MONTH, .keep_all = TRUE)
} else { data.frame(RID = numeric(), V_MONTH = numeric(), FAQ = numeric()) }

df_fsx <- if (!is.null(fsx_raw)) {
  fsx_raw %>% 
    mutate(
      V_MONTH = parse_viscode_to_month(get_viscode(.)), 
      Ventricles = coalesce(!!!select(., any_of(c("Ventricles", "ST83CV")))), 
      Hippocampus = coalesce(!!!select(., any_of(c("Hippocampus", "ST29SV"))))
    ) %>% 
    filter(!is.na(V_MONTH)) %>% 
    select(RID, V_MONTH, any_of(c("Ventricles", "Hippocampus"))) %>% 
    distinct(RID, V_MONTH, .keep_all = TRUE)
} else { data.frame(RID = numeric(), V_MONTH = numeric(), Ventricles = numeric(), Hippocampus = numeric()) }

# 7. MERGE, IMPUTE, AND CREATE MARKOV PAIRS
df_merged <- df_dx_clean %>%
  left_join(df_demo, by = "RID") %>% 
  left_join(df_mmse, by = c("RID", "V_MONTH")) %>%
  left_join(df_cdr, by = c("RID", "V_MONTH")) %>% 
  left_join(df_faq, by = c("RID", "V_MONTH")) %>%
  left_join(df_fsx, by = c("RID", "V_MONTH"))

for (col in c("PTGENDER", "MMSE", "CDRSB", "FAQ", "Ventricles", "Hippocampus")) {
  if (!col %in% names(df_merged)) {
    df_merged[[col]] <- NA
  }
}

# Longitudinal forward/backward fill per patient, followed by group median fallback
df_imputed <- df_merged %>%
  arrange(RID, V_MONTH) %>% 
  group_by(RID) %>%
  fill(PTGENDER, MMSE, CDRSB, FAQ, Ventricles, Hippocampus, .direction = "downup") %>% 
  ungroup() %>%
  group_by(DX) %>%
  mutate(
    MMSE        = if_else(is.na(MMSE), median(MMSE, na.rm = TRUE), MMSE),
    CDRSB       = if_else(is.na(CDRSB), median(CDRSB, na.rm = TRUE), CDRSB),
    FAQ         = if_else(is.na(FAQ), median(FAQ, na.rm = TRUE), FAQ),
    Ventricles  = if_else(is.na(Ventricles), median(Ventricles, na.rm = TRUE), Ventricles),
    Hippocampus = if_else(is.na(Hippocampus), median(Hippocampus, na.rm = TRUE), Hippocampus)
  ) %>% 
  ungroup()

df_imputed$PTGENDER[is.na(df_imputed$PTGENDER)] <- "Unknown"

# CONSTRUCT MARKOV TRANSITION PAIRS
state_levels <- c("CN", "MCI", "AD")

df_pairs <- df_imputed %>%
  arrange(RID, V_MONTH) %>% 
  group_by(RID) %>% 
  mutate(
    next_DX = lead(DX),
    next_V_MONTH = lead(V_MONTH),
    DELTA_MONTHS = next_V_MONTH - V_MONTH
  ) %>% 
  ungroup() %>%
  filter(!is.na(next_DX)) %>%
  mutate(
    DX = factor(DX, levels = state_levels), 
    next_DX = factor(next_DX, levels = state_levels)
  )

# 8. COMPUTE TRANSITION MATRIX
counts_matrix <- table(df_pairs$DX, df_pairs$next_DX)
P_matrix      <- prop.table(counts_matrix, margin = 1)
P_matrix[is.nan(P_matrix)] <- 0

# 9. REORDER & EXPORT FINAL DATASETS
# Primary clinical pairs dataset
df_final_transitions <- df_pairs %>%
  select(
    RID, V_MONTH, next_V_MONTH, DELTA_MONTHS, DX, next_DX, 
    PTGENDER, MMSE, CDRSB, FAQ, Ventricles, Hippocampus
  )

# Blockchain payload format (flat numeric structure for chaincode integration)
df_blockchain_payload <- df_final_transitions %>%
  mutate(
    SEX_NUM = ifelse(PTGENDER == "Female", 1, 0),
    CURRENT_STATE_NUM = as.numeric(DX) - 1,   # CN=0, MCI=1, AD=2
    NEXT_STATE_NUM    = as.numeric(next_DX) - 1
  ) %>%
  select(
    RID, V_MONTH, DELTA_MONTHS, SEX_NUM, 
    MMSE, CDRSB, FAQ, Ventricles, Hippocampus, 
    CURRENT_STATE_NUM, NEXT_STATE_NUM
  )

# Save files
file_p_matrix    <- file.path(OUTPUT_DIR, "markov_transition_matrix.csv")
file_transitions <- file.path(OUTPUT_DIR, "patient_transitions_pairs.csv")
file_blockchain  <- file.path(OUTPUT_DIR, "hyperledger_chaincode_payload.csv")

write.csv(as.data.frame.matrix(P_matrix), file_p_matrix)
write.csv(df_final_transitions, file_transitions, row.names = FALSE)
write.csv(df_blockchain_payload, file_blockchain, row.names = FALSE)

# ==========================================================================
# 10. CONTINUOUS-TIME MARKOV MODEL WITH COVARIATES (msm)
# ==========================================================================
cat("\n--> Fitting Continuous-Time Markov Model with Covariates...\n")

df_msm <- df_imputed %>%
  mutate(
    state = case_when(
      DX == "CN"  ~ 1,
      DX == "MCI" ~ 2,
      DX == "AD"  ~ 3
    ),
    Hippocampus_scaled = as.numeric(scale(Hippocampus)),
    MMSE_scaled        = as.numeric(scale(MMSE))
  ) %>%
  arrange(RID, V_MONTH) %>%
  filter(!is.na(state)) %>%
  # FIX 1: Remove patients with only one observation
  group_by(RID) %>%
  filter(n() > 1) %>%
  # FIX 2: Ensure no duplicate time points (delta t = 0) exist
  distinct(RID, V_MONTH, .keep_all = TRUE) %>%
  ungroup()

# FIX 3: Update Initial Q-Matrix
# We replace strict 0s in the backward transitions with small non-zero 
# probabilities so the optimizer can handle noisy data (like AD -> MCI).
q_initial <- rbind(
  c( 0.00,  0.10,  0.01),
  c( 0.05,  0.00,  0.20),
  c( 0.01,  0.05,  0.00)  # Changed from c(0,0,0)
)

# Fit the msm model
msm_covariate_model <- msm(
  formula = state ~ V_MONTH,     
  subject = RID,                 
  data = df_msm,
  qmatrix = q_initial,            
  covariates = ~ Hippocampus_scaled + MMSE_scaled,
  control = list(fnscale = 4000) 
)

cat("--> MSM MODEL HAZARD RATIOS (Hippocampus & MMSE):\n")
print(hazard.msm(msm_covariate_model))

cat("\n--> MSM 5-YEAR PROBABILITY FORECAST (Sample Profile: Hippocampus z=-1.5, MMSE z=0):\n")
patient_profile <- list(Hippocampus_scaled = -1.5, MMSE_scaled = 0)

# Forecast using the successfully built model
prob_matrix_5yr <- pmatrix.msm(msm_covariate_model, t = 60, covariates = patient_profile)
rownames(prob_matrix_5yr) <- c("CN", "MCI", "AD")
colnames(prob_matrix_5yr) <- c("CN", "MCI", "AD")

print(round(prob_matrix_5yr, 3))
cat("======================================================\n\n")
cat("[SUCCESS] Pipeline completed successfully!\n")
cat("Total Transition Pairs Generated: ", nrow(df_final_transitions), "\n")
cat("Output Files:\n")
cat(" - Matrix:             ", file_p_matrix, "\n")
cat(" - Transition Dataset: ", file_transitions, "\n")
cat(" - Blockchain Payload: ", file_blockchain, "\n\n")

cat("--> MSM MODEL HAZARD RATIOS (Hippocampus & MMSE):\n")
print(hazard.msm(msm_covariate_model))

cat("\n--> MSM 5-YEAR PROBABILITY FORECAST (Sample Profile: Hippocampus z=-1.5, MMSE z=0):\n")
patient_profile <- list(Hippocampus_scaled = -1.5, MMSE_scaled = 0)
prob_matrix_5yr <- pmatrix.msm(msm_covariate_model, t = 60, covariates = patient_profile)
rownames(prob_matrix_5yr) <- c("CN", "MCI", "AD")
colnames(prob_matrix_5yr) <- c("CN", "MCI", "AD")
print(round(prob_matrix_5yr, 3))
cat("======================================================\n\n")