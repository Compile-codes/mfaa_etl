# MFAA ETL

A Python ETL script that extracts broker data from the MFAA Find a Broker directory, cleans and validates the records, removes duplicates, and exports a final CSV for downstream analysis.

## Overview

This project scrapes accredited broker profiles from the MFAA directory and produces a cleaned dataset containing broker names, company names, locations, phone numbers, emails, profile URLs, and basic data-quality flags.

The pipeline performs:

- extraction of broker profile slugs from the MFAA AJAX endpoint
- profile scraping for each broker page
- normalization of text, phone numbers, and emails
- validation of Australian mobile numbers and email addresses
- deduplication using normalized `name + company`
- export of a final clean CSV

## Repository Structure

```bash
mfaa_etl/
├── mfaa_etl.py
└── README.md
```
