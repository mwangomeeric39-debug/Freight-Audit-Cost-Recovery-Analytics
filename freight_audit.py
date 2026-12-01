
import csv
import sqlite3
import sys
import re
from pathlib import Path
from datetime import datetime

# ============================================================
# NEXAL FREIGHT AUDIT
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

INVOICES_FILE = BASE_DIR / "invoices_raw.csv"
RATES_FILE = BASE_DIR / "contract_rates.csv"
APPROVED_FILE = BASE_DIR / "approved_charges.csv"
SHIPMENTS_FILE = BASE_DIR / "shipments.csv"
GROUND_TRUTH_FILE = BASE_DIR / "ground_truth.csv"

DATABASE_FILE = BASE_DIR / "freight_audit.db"
FINDINGS_FILE = BASE_DIR / "findings.csv"
ISSUE_SUMMARY_FILE = BASE_DIR / "summary_by_issue.csv"
CARRIER_SUMMARY_FILE = BASE_DIR / "summary_by_carrier.csv"


# ============================================================
# 1. GENERAL CLEANING FUNCTIONS
# ============================================================

def normalize_header(value):
    value = (value or "").strip().lower()
    return re.sub(r"[^a-z0-9]+", "_", value).strip("_")


def clean_text(value):
    return (value or "").strip()


def clean_carrier(value):
    value = clean_text(value)
    return re.sub(r"\s+", " ", value).upper()


def clean_money(value):
    """Convert currency strings into numeric values."""
    value = clean_text(value)

    if not value:
        return 0.0

    negative = value.startswith("(") and value.endswith(")")
    value = value.strip("()")

    value = re.sub(
        r"(?i)\bKES\b|\bUSD\b|\bKSH\b",
        "",
        value
    )
    value = value.replace(",", "")
    value = value.replace("$", "")
    value = value.replace("€", "")
    value = value.replace("£", "")
    value = value.replace(" ", "")

    if value.upper() in {"-", "—", "N/A", "NA", "NULL", "NONE"}:
        return 0.0

    try:
        number = float(value)
    except ValueError:
        raise ValueError(f"Invalid money value: {value!r}")

    return -number if negative else number


def clean_date(value):
    """Accept common date formats and return YYYY-MM-DD."""
    value = clean_text(value)

    if not value:
        return None

    formats = [
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%m/%d/%Y",
        "%d %b %Y",
        "%d-%b-%y",
        "%d-%b-%Y",
        "%d-%m-%Y",
        "%Y/%m/%d",
        "%d/%m/%y",
        "%m/%d/%y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass

    raise ValueError(f"Unrecognised date: {value!r}")


def parse_percentage(value):
    """Convert 12%, 12, or 0.12 into a decimal percentage."""
    value = clean_text(value)

    if not value:
        return 0.0

    has_percent = "%" in value
    number = clean_money(value.replace("%", ""))

    if has_percent or number > 1:
        return number / 100.0

    return number


# ============================================================
# 2. CSV READING AND COLUMN ALIASES
# ============================================================

ALIASES = {
    "invoice_id": [
        "invoice_id", "invoice_number", "invoice_no",
        "bill_number", "billing_id", "invoice"
    ],
    "carrier": [
        "carrier", "carrier_name", "vendor", "vendor_name",
        "supplier", "supplier_name", "transport_provider"
    ],
    "shipment_id": [
        "shipment_id", "shipment_number", "shipment_no",
        "load_id", "tracking_number", "tracking_no"
    ],
    "invoice_date": [
        "invoice_date", "billing_date", "bill_date", "date"
    ],
    "base_charge": [
        "base_charge", "linehaul", "linehaul_charge",
        "transportation_charge", "freight_charge",
        "base_rate", "base_amount"
    ],
    "fuel_surcharge": [
        "fuel_surcharge", "fuel_charge", "fuel_fee",
        "fuel_surcharge_amount"
    ],
    "accessorial_charges": [
        "accessorial_charges", "accessorial_amount",
        "additional_charges", "other_charges", "fees"
    ],
    "total_amount": [
        "total_amount", "invoice_total", "total",
        "amount_due", "grand_total", "total_charge"
    ],
    "charge_type": [
        "charge_type", "accessorial_type", "fee_type",
        "charge_description", "description", "charge_name",
        "charge_desc"
    ],
    "contract_base_rate": [
        "contract_base_rate", "contract_rate", "base_rate",
        "agreed_rate", "negotiated_rate", "rate_amount"
    ],
    "fuel_cap_pct": [
        "fuel_cap_pct", "fuel_cap_percent", "fuel_cap",
        "fuel_surcharge_cap", "max_fuel_pct", "fuel_rate"
    ],
    "approved_charge": [
        "approved_charge", "charge_type", "accessorial_type",
        "charge_name", "approved_fee", "description",
        "charge_desc"
    ],
    "promised_delivery_date": [
        "promised_delivery_date", "expected_delivery_date",
        "scheduled_delivery_date", "delivery_due_date",
        "sla_delivery_date"
    ],
    "actual_delivery_date": [
        "actual_delivery_date", "delivery_date",
        "delivered_date", "proof_of_delivery_date"
    ],
    "late_penalty_amount": [
        "late_penalty_amount", "late_delivery_penalty",
        "service_credit_due", "penalty_due", "sla_credit_due"
    ],
    "penalty_credit": [
        "penalty_credit", "credit_amount", "sla_credit",
        "service_credit", "late_credit"
    ],
}


def read_csv(path):
    if not path.exists():
        raise FileNotFoundError(f"Required file not found: {path.name}")

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        if not reader.fieldnames:
            raise ValueError(f"{path.name} has no column headers.")

        rows = []

        for raw_row in reader:
            row = {
                normalize_header(key): clean_text(value)
                for key, value in raw_row.items()
                if key is not None
            }

            if any(row.values()):
                rows.append(row)

    print(f"Read {len(rows)} rows from {path.name}")
    return rows


def get_value(row, field, required=False, default=""):
    candidates = [field] + ALIASES.get(field, [])

    for candidate in candidates:
        key = normalize_header(candidate)

        if key in row and row[key] != "":
            return row[key]

    if required:
        raise ValueError(
            f"Missing required column '{field}'. "
            f"Available columns: {', '.join(row.keys())}"
        )

    return default


def get_money(row, field, required=False):
    value = get_value(row, field, required=required)

    if value == "":
        return 0.0

    return clean_money(value)


def get_date(row, field, required=False):
    value = get_value(row, field, required=required)

    if value == "":
        return None

    return clean_date(value)


# ============================================================
# 3. CLEAN INVOICES
# ============================================================

def clean_invoices(rows):
    cleaned = []
    errors = []

    for row_number, row in enumerate(rows, start=2):
        try:
            invoice_id = get_value(row, "invoice_id", required=True)
            carrier = clean_carrier(
                get_value(row, "carrier", required=True)
            )

            if not invoice_id:
                raise ValueError("Invoice ID is empty.")

            if not carrier:
                raise ValueError("Carrier is empty.")

            cleaned.append({
                "invoice_id": invoice_id,
                "carrier": carrier,
                "shipment_id": get_value(row, "shipment_id"),
                "invoice_date": get_date(
                    row, "invoice_date", required=True
                ),
                "base_charge": get_money(row, "base_charge"),
                "fuel_surcharge": get_money(row, "fuel_surcharge"),
                "accessorial_charges": get_money(
                    row, "accessorial_charges"
                ),
                "total_amount": get_money(
                    row, "total_amount", required=True
                ),
                "charge_type": clean_text(
                    get_value(row, "charge_type")
                ).upper(),
            })

        except (ValueError, TypeError) as error:
            errors.append(f"Row {row_number}: {error}")

    if errors:
        print("\nInvoice cleaning errors:")

        for error in errors[:25]:
            print(" ", error)

        if len(errors) > 25:
            print(f"  ... plus {len(errors) - 25} more errors")

        raise ValueError(
            f"{len(errors)} invoice row(s) could not be cleaned."
        )

    return cleaned


# ============================================================
# 4. CLEAN CONTRACT RATES
# ============================================================

def clean_contract_rates(rows):
    cleaned = []

    for row_number, row in enumerate(rows, start=2):
        try:
            carrier = clean_carrier(
                get_value(row, "carrier", required=True)
            )

            base_rate = get_money(
                row, "contract_base_rate", required=True
            )

            fuel_cap = parse_percentage(
                get_value(row, "fuel_cap_pct")
            )

            cleaned.append({
                "carrier": carrier,
                "contract_base_rate": base_rate,
                "fuel_cap_pct": fuel_cap,
            })

        except (ValueError, TypeError) as error:
            raise ValueError(
                f"Contract rates row {row_number}: {error}"
            ) from error

    return cleaned


# ============================================================
# 5. CLEAN APPROVED CHARGES
# ============================================================

def clean_approved_charges(rows):
    cleaned = []

    for row_number, row in enumerate(rows, start=2):
        try:
            carrier = clean_carrier(
                get_value(row, "carrier", required=True)
            )

            charge = clean_text(
                get_value(row, "approved_charge", required=True)
            ).upper()

            if not carrier:
                raise ValueError("Carrier is empty.")

            if not charge:
                raise ValueError("Charge description is empty.")

            cleaned.append({
                "carrier": carrier,
                "charge_type": charge,
            })

        except (ValueError, TypeError) as error:
            raise ValueError(
                f"Approved charges row {row_number}: {error}"
            ) from error

    return cleaned


# ============================================================
# 6. CLEAN SHIPMENTS
# ============================================================

def clean_shipments(rows):
    cleaned = []

    for row_number, row in enumerate(rows, start=2):
        try:
            shipment_id = get_value(
                row, "shipment_id", required=True
            )

            cleaned.append({
                "shipment_id": shipment_id,
                "promised_delivery_date": get_date(
                    row, "promised_delivery_date"
                ),
                "actual_delivery_date": get_date(
                    row, "actual_delivery_date"
                ),
                "late_penalty_amount": get_money(
                    row, "late_penalty_amount"
                ),
                "penalty_credit": get_money(
                    row, "penalty_credit"
                ),
            })

        except (ValueError, TypeError) as error:
            raise ValueError(
                f"Shipments row {row_number}: {error}"
            ) from error

    return cleaned


# ============================================================
# 7. DATABASE SETUP
# ============================================================

def setup_database():
    # Rebuild the database from the CSV source files each run.
    # Existing database content will be replaced.
    if DATABASE_FILE.exists():
        DATABASE_FILE.unlink()

    connection = sqlite3.connect(DATABASE_FILE)
    connection.row_factory = sqlite3.Row

    connection.executescript("""
        CREATE TABLE contract_rates (
            carrier TEXT NOT NULL,
            contract_base_rate REAL NOT NULL,
            fuel_cap_pct REAL NOT NULL
        );

        CREATE TABLE approved_charges (
            carrier TEXT NOT NULL,
            charge_type TEXT NOT NULL
        );

        CREATE TABLE shipments (
            shipment_id TEXT NOT NULL,
            promised_delivery_date TEXT,
            actual_delivery_date TEXT,
            late_penalty_amount REAL NOT NULL DEFAULT 0,
            penalty_credit REAL NOT NULL DEFAULT 0
        );

        CREATE TABLE invoices (
            invoice_id TEXT NOT NULL,
            carrier TEXT NOT NULL,
            shipment_id TEXT,
            invoice_date TEXT,
            base_charge REAL NOT NULL DEFAULT 0,
            fuel_surcharge REAL NOT NULL DEFAULT 0,
            accessorial_charges REAL NOT NULL DEFAULT 0,
            total_amount REAL NOT NULL DEFAULT 0,
            charge_type TEXT
        );

        CREATE TABLE audit_findings (
            invoice_id TEXT,
            carrier TEXT,
            shipment_id TEXT,
            issue_type TEXT,
            flagged_amount REAL NOT NULL DEFAULT 0,
            explanation TEXT
        );
    """)

    connection.commit()
    return connection


def load_data(connection, invoices, rates, approved, shipments):
    connection.executemany("""
        INSERT INTO invoices (
            invoice_id, carrier, shipment_id, invoice_date,
            base_charge, fuel_surcharge, accessorial_charges,
            total_amount, charge_type
        )
        VALUES (
            :invoice_id, :carrier, :shipment_id, :invoice_date,
            :base_charge, :fuel_surcharge, :accessorial_charges,
            :total_amount, :charge_type
        )
    """, invoices)

    connection.executemany("""
        INSERT INTO contract_rates (
            carrier, contract_base_rate, fuel_cap_pct
        )
        VALUES (
            :carrier, :contract_base_rate, :fuel_cap_pct
        )
    """, rates)

    connection.executemany("""
        INSERT INTO approved_charges (carrier, charge_type)
        VALUES (:carrier, :charge_type)
    """, approved)

    connection.executemany("""
        INSERT INTO shipments (
            shipment_id, promised_delivery_date,
            actual_delivery_date, late_penalty_amount,
            penalty_credit
        )
        VALUES (
            :shipment_id, :promised_delivery_date,
            :actual_delivery_date, :late_penalty_amount,
            :penalty_credit
        )
    """, shipments)

    connection.commit()


# ============================================================
# 8. AUDIT RULES
# ============================================================

def run_audit(connection):
    connection.execute("DELETE FROM audit_findings")

    # RULE 1: Duplicate invoice IDs.
    connection.execute("""
        INSERT INTO audit_findings
        SELECT
            i.invoice_id,
            i.carrier,
            i.shipment_id,
            'DUPLICATE_BILLING',
            i.total_amount,
            'Invoice ID appears more than once. Verify whether '
            || 'the invoice was billed or paid twice.'
        FROM invoices i
        WHERE i.rowid > (
            SELECT MIN(x.rowid)
            FROM invoices x
            WHERE x.invoice_id = i.invoice_id
        );
    """)

    # RULE 2: Base charge above configured contract rate.
    connection.execute("""
        INSERT INTO audit_findings
        SELECT
            i.invoice_id,
            i.carrier,
            i.shipment_id,
            'BASE_CHARGE_ABOVE_CONTRACT',
            ROUND(i.base_charge - r.contract_base_rate, 2),
            'Base charge exceeds the configured contract rate.'
        FROM invoices i
        JOIN (
            SELECT carrier, MAX(contract_base_rate) AS contract_base_rate
            FROM contract_rates
            GROUP BY carrier
        ) r ON r.carrier = i.carrier
        WHERE i.base_charge > r.contract_base_rate + 0.01;
    """)

    # RULE 3: Fuel surcharge above configured cap.
    connection.execute("""
        INSERT INTO audit_findings
        SELECT
            i.invoice_id,
            i.carrier,
            i.shipment_id,
            'FUEL_SURCHARGE_ABOVE_CAP',
            ROUND(
                i.fuel_surcharge - (
                    i.base_charge * r.fuel_cap_pct
                ),
                2
            ),
            'Fuel surcharge exceeds the configured cap. Confirm '
            || 'the contract calculation method before claiming recovery.'
        FROM invoices i
        JOIN (
            SELECT carrier, MAX(fuel_cap_pct) AS fuel_cap_pct
            FROM contract_rates
            GROUP BY carrier
        ) r ON r.carrier = i.carrier
        WHERE r.fuel_cap_pct > 0
          AND i.fuel_surcharge >
              i.base_charge * r.fuel_cap_pct + 0.01;
    """)

    # RULE 4: Accessorial charge not listed as approved.
    connection.execute("""
        INSERT INTO audit_findings
        SELECT
            i.invoice_id,
            i.carrier,
            i.shipment_id,
            'UNAPPROVED_ACCESSORIAL',
            i.accessorial_charges,
            'Charge description is not listed in the approved-charge '
            || 'file. Verify contract terms and shipment evidence.'
        FROM invoices i
        WHERE TRIM(COALESCE(i.charge_type, '')) <> ''
          AND i.accessorial_charges > 0.01
          AND NOT EXISTS (
              SELECT 1
              FROM approved_charges a
              WHERE a.carrier = i.carrier
                AND UPPER(TRIM(a.charge_type)) =
                    UPPER(TRIM(i.charge_type))
          );
    """)

    # RULE 5: Late delivery with an outstanding configured credit.
    connection.execute("""
        INSERT INTO audit_findings
        SELECT
            i.invoice_id,
            i.carrier,
            i.shipment_id,
            'MISSING_OR_SHORT_LATE_CREDIT',
            ROUND(
                MAX(0, s.late_penalty_amount - s.penalty_credit),
                2
            ),
            'Shipment was delivered after the promised date and '
            || 'the configured penalty is not fully credited.'
        FROM invoices i
        JOIN shipments s ON s.shipment_id = i.shipment_id
        WHERE s.promised_delivery_date IS NOT NULL
          AND s.actual_delivery_date IS NOT NULL
          AND s.actual_delivery_date > s.promised_delivery_date
          AND s.late_penalty_amount > s.penalty_credit + 0.01;
    """)

    # RULE 6: Invoice total exceeds the recorded component sum.
    connection.execute("""
        INSERT INTO audit_findings
        SELECT
            i.invoice_id,
            i.carrier,
            i.shipment_id,
            'INVOICE_TOTAL_MISMATCH',
            ROUND(
                i.total_amount - (
                    i.base_charge
                    + i.fuel_surcharge
                    + i.accessorial_charges
                ),
                2
            ),
            'Invoice total exceeds the sum of the recorded charge '
            || 'components. Check for omitted line items or arithmetic errors.'
        FROM invoices i
        WHERE i.total_amount > (
            i.base_charge
            + i.fuel_surcharge
            + i.accessorial_charges
        ) + 0.01;
    """)

    connection.commit()


# ============================================================
# 9. EXPORT CSV REPORTS
# ============================================================

def export_query(connection, sql, output_path):
    cursor = connection.execute(sql)
    headers = [column[0] for column in cursor.description]
    rows = cursor.fetchall()

    with output_path.open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.writer(file)
        writer.writerow(headers)
        writer.writerows(rows)

    print(f"Created {output_path.name}: {len(rows)} rows")
    return len(rows)


def export_reports(connection):
    count = export_query(
        connection,
        """
        SELECT
            invoice_id,
            carrier,
            shipment_id,
            issue_type,
            flagged_amount,
            explanation
        FROM audit_findings
        ORDER BY carrier, invoice_id, issue_type
        """,
        FINDINGS_FILE
    )

    export_query(
        connection,
        """
        SELECT
            issue_type,
            COUNT(*) AS finding_count,
            ROUND(SUM(flagged_amount), 2) AS flagged_amount_total
        FROM audit_findings
        GROUP BY issue_type
        ORDER BY flagged_amount_total DESC
        """,
        ISSUE_SUMMARY_FILE
    )

    export_query(
        connection,
        """
        SELECT
            carrier,
            COUNT(*) AS finding_count,
            ROUND(SUM(flagged_amount), 2) AS flagged_amount_total
        FROM audit_findings
        GROUP BY carrier
        ORDER BY flagged_amount_total DESC
        """,
        CARRIER_SUMMARY_FILE
    )

    return count


# ============================================================
# 10. DATA QUALITY SUMMARY
# ============================================================

def print_data_quality(connection):
    print("\nDATA QUALITY CHECKS")
    print("-" * 40)

    checks = [
        (
            "Invoice rows",
            "SELECT COUNT(*) FROM invoices"
        ),
        (
            "Distinct invoice IDs",
            "SELECT COUNT(DISTINCT invoice_id) FROM invoices"
        ),
        (
            "Contract-rate rows",
            "SELECT COUNT(*) FROM contract_rates"
        ),
        (
            "Approved-charge rows",
            "SELECT COUNT(*) FROM approved_charges"
        ),
        (
            "Shipment rows",
            "SELECT COUNT(*) FROM shipments"
        ),
        (
            "Carriers without contract rates",
            """
            SELECT COUNT(DISTINCT i.carrier)
            FROM invoices i
            LEFT JOIN contract_rates r ON r.carrier = i.carrier
            WHERE r.carrier IS NULL
            """
        ),
    ]

    for label, sql in checks:
        result = connection.execute(sql).fetchone()[0]
        print(f"{label}: {result}")


# ============================================================
# 11. MAIN PROGRAM
# ============================================================

def main():
    print("=" * 55)
    print("NEXAL FREIGHT AUDIT")
    print("=" * 55)
    print(f"Folder: {BASE_DIR}")

    required_files = [
        INVOICES_FILE,
        RATES_FILE,
        APPROVED_FILE,
        SHIPMENTS_FILE,
    ]

    for path in required_files:
        if not path.exists():
            raise FileNotFoundError(
                f"Required file missing: {path.name}"
            )

    invoice_rows = clean_invoices(read_csv(INVOICES_FILE))
    rate_rows = clean_contract_rates(read_csv(RATES_FILE))
    approved_rows = clean_approved_charges(read_csv(APPROVED_FILE))
    shipment_rows = clean_shipments(read_csv(SHIPMENTS_FILE))

    print("\nCLEANING COMPLETE")
    print(f"Invoices: {len(invoice_rows)}")
    print(f"Contract rates: {len(rate_rows)}")
    print(f"Approved charges: {len(approved_rows)}")
    print(f"Shipments: {len(shipment_rows)}")

    connection = setup_database()

    try:
        load_data(
            connection,
            invoice_rows,
            rate_rows,
            approved_rows,
            shipment_rows
        )

        print("\nRunning audit rules...")
        run_audit(connection)
        print_data_quality(connection)

        finding_count = export_reports(connection)

        total_flagged = connection.execute("""
            SELECT ROUND(COALESCE(SUM(flagged_amount), 0), 2)
            FROM audit_findings
        """).fetchone()[0]

        print("\n" + "=" * 55)
        print("AUDIT RUN COMPLETE")
        print("=" * 55)
        print(f"Findings generated: {finding_count}")
        print(f"Total flagged amount: {total_flagged:,.2f}")
        print(f"Database: {DATABASE_FILE.name}")
        print(f"Findings: {FINDINGS_FILE.name}")
        print(f"Issue summary: {ISSUE_SUMMARY_FILE.name}")
        print(f"Carrier summary: {CARRIER_SUMMARY_FILE.name}")

        if GROUND_TRUTH_FILE.exists():
            print(
                "\nNote: ground_truth.csv exists, but this version "
                "does not yet calculate precision or recall from it."
            )

        print(
            "\nIMPORTANT: Flagged amounts are preliminary estimates, "
            "not confirmed recoveries. Findings can overlap and must "
            "be checked against contracts, invoices, and payment records."
        )

    finally:
        connection.close()


if __name__ == "__main__":
    try:
        main()
    except (FileNotFoundError, ValueError, sqlite3.Error) as error:
        print(f"\nERROR: {error}")
        print("Check the file names, CSV headers, and source values.")
        sys.exit(1)
