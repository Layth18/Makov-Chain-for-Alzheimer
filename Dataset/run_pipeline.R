# ==============================================================================
# ADNIMERGE2 -> visit-level table for the Alzheimer's transition models
# ==============================================================================
#
# Writes Dataset/output/adni_visits.csv: one row per (patient, diagnosis visit),
# with the diagnosis and the covariates measured at that visit.
#
# What this script deliberately does NOT do (done in Python, per training fold):
#   * imputation: missing stays NA. Median fill must be learned on training
#     patients only, and filling by diagnosis group leaks the label.
#   * backward fill: a visit must never borrow a value measured later.
#   * transition pairs and transition matrices.
#
# Matching is by date, not by visit code: clinical baselines are coded "sc" while
# diagnoses are "bl", and MRI visits are "scmri", so code-based joins silently fail.
#
# Run from the project root (Stage/):   Rscript Dataset/run_pipeline.R
# ==============================================================================

suppressPackageStartupMessages({
  library(dplyr)
})

DATA_DIR   <- file.path("Dataset", "data")
OUTPUT_DIR <- file.path("Dataset", "output")
WINDOW_DAYS <- 90       # a measurement belongs to a visit if taken within +/- 90 days
MIN_GAP_DAYS <- 60      # visits closer than this (e.g. screening + baseline) are merged

if (!dir.exists(DATA_DIR)) stop("Run from the project root: Dataset/data/ not found.")
dir.create(OUTPUT_DIR, showWarnings = FALSE, recursive = TRUE)

load_table <- function(name) {
  env <- new.env()
  suppressWarnings(load(file.path(DATA_DIR, paste0(name, ".rda")), envir = env))
  get(ls(env)[1], envir = env)
}

# Attach to every visit (RID, DATE) the nearest row of `measure` (RID, MDATE, ...)
# taken within WINDOW_DAYS. Ties go to the earlier measurement.
attach_nearest <- function(visits, measure, cols) {
  visits %>%
    select(RID, DATE) %>%
    inner_join(measure, by = "RID", relationship = "many-to-many") %>%
    mutate(gap = abs(as.numeric(MDATE - DATE))) %>%
    filter(gap <= WINDOW_DAYS) %>%
    group_by(RID, DATE) %>%
    arrange(gap, MDATE, .by_group = TRUE) %>%
    slice(1) %>%
    ungroup() %>%
    select(RID, DATE, all_of(cols)) %>%
    right_join(visits, by = c("RID", "DATE"))
}

# ---- 1. Diagnoses -------------------------------------------------------------
message("--> diagnoses")
dx <- load_table("DXSUM") %>%
  transmute(
    RID  = as.integer(RID),
    DATE = as.Date(EXAMDATE),
    DX   = recode(as.character(DIAGNOSIS), "CN" = "CN", "MCI" = "MCI", "Dementia" = "AD",
                  .default = NA_character_)
  ) %>%
  filter(!is.na(RID), !is.na(DATE), !is.na(DX)) %>%
  distinct(RID, DATE, .keep_all = TRUE) %>%
  arrange(RID, DATE) %>%
  group_by(RID) %>%
  # merge visits that are too close (keep the later one, typically "bl" after "sc")
  filter(is.na(lead(DATE)) | as.numeric(lead(DATE) - DATE) >= MIN_GAP_DAYS) %>%
  mutate(V_MONTH = round(as.numeric(DATE - first(DATE)) / 30.4375, 2)) %>%
  ungroup()

# ---- 2. Demographics (time-invariant) ----------------------------------------
message("--> demographics")
apoe4_count <- function(g) ifelse(is.na(g), NA_integer_, lengths(regmatches(g, gregexpr("4", g))))

adsl <- load_table("ADSL") %>%
  transmute(
    RID      = as.integer(SUBJID),
    AGE_BL   = as.numeric(AGE),
    ENRLDT   = as.Date(ENRLDT),
    FEMALE   = case_when(SEX == "Female" ~ 1L, SEX == "Male" ~ 0L, TRUE ~ NA_integer_),
    PTEDUCAT = as.numeric(EDUC),
    APOE4    = apoe4_count(as.character(APOE))
  ) %>%
  distinct(RID, .keep_all = TRUE)

visits <- dx %>%
  left_join(adsl, by = "RID") %>%
  group_by(RID) %>%
  mutate(ref_date = coalesce(ENRLDT, first(DATE))) %>%
  ungroup() %>%
  mutate(AGE = round(AGE_BL + as.numeric(DATE - ref_date) / 365.25, 2)) %>%
  select(-AGE_BL, -ENRLDT, -ref_date)

# ---- 3. Clinical scores ------------------------------------------------------
message("--> clinical scores")
score_table <- function(name, column, out) {
  load_table(name) %>%
    transmute(RID = as.integer(RID), MDATE = as.Date(VISDATE), !!out := as.numeric(.data[[column]])) %>%
    filter(!is.na(RID), !is.na(MDATE), !is.na(.data[[out]]))
}
visits <- visits %>%
  attach_nearest(score_table("MMSE", "MMSCORE", "MMSE"), "MMSE") %>%
  attach_nearest(score_table("CDR", "CDRSB", "CDRSB"), "CDRSB") %>%
  attach_nearest(score_table("FAQ", "FAQTOTAL", "FAQ"), "FAQ")

# ---- 4. Hippocampal volume (all FreeSurfer releases, harmonised) -------------
# Volume = left (ST29SV) + right (ST88SV) hippocampus, divided by intracranial
# volume (ST10CV). Each FreeSurfer release measures differently, so the ratio is
# turned into a z-score against cognitively normal visits *of the same release*.
message("--> MRI")
fs_releases <- c(UCSFFSX = 1, UCSFFSX51 = 2, UCSFFSX6 = 3, UCSFFSX7 = 4)
mri <- bind_rows(lapply(names(fs_releases), function(name) {
  load_table(name) %>%
    filter(is.na(OVERALLQC) | OVERALLQC != "Fail") %>%
    transmute(
      RID = as.integer(RID), MDATE = as.Date(EXAMDATE),
      HIPPO_ICV = 1000 * (as.numeric(ST29SV) + as.numeric(ST88SV)) / as.numeric(ST10CV),
      FS_RELEASE = fs_releases[[name]]
    ) %>%
    filter(!is.na(RID), !is.na(MDATE), is.finite(HIPPO_ICV))
})) %>%
  # the same scan processed by several releases: keep the newest release
  group_by(RID, MDATE) %>% slice_max(FS_RELEASE, n = 1, with_ties = FALSE) %>% ungroup()

visits <- visits %>% attach_nearest(mri, c("HIPPO_ICV", "FS_RELEASE"))

cn_reference <- visits %>%
  filter(DX == "CN", !is.na(HIPPO_ICV)) %>%
  group_by(FS_RELEASE) %>%
  summarise(cn_mean = mean(HIPPO_ICV), cn_sd = sd(HIPPO_ICV), .groups = "drop")

visits <- visits %>%
  left_join(cn_reference, by = "FS_RELEASE") %>%
  mutate(HIPPO_Z = round((HIPPO_ICV - cn_mean) / cn_sd, 4)) %>%
  select(-cn_mean, -cn_sd)

# ---- 5. Export ---------------------------------------------------------------
visits <- visits %>%
  arrange(RID, DATE) %>%
  select(RID, DATE, V_MONTH, DX, AGE, FEMALE, PTEDUCAT, APOE4,
         MMSE, CDRSB, FAQ, HIPPO_ICV, HIPPO_Z, FS_RELEASE)

out_file <- file.path(OUTPUT_DIR, "adni_visits.csv")
write.csv(visits, out_file, row.names = FALSE)

cat("\n[OK] ", nrow(visits), " visits from ", n_distinct(visits$RID), " patients -> ", out_file, "\n", sep = "")
cat("Share of visits with each covariate observed:\n")
print(round(colMeans(!is.na(visits[, c("AGE", "FEMALE", "PTEDUCAT", "APOE4", "MMSE", "CDRSB", "FAQ", "HIPPO_Z")])), 3))
print(table(visits$DX))
