import pandas as pd

def run_freight_audit(invoices_file, rates_file):
    print("--- Starting Freight Audit MVP Execution ---\n")
    
    try:
        # 1. Load the CSV files
        invoices_df = pd.read_csv(invoices_file)
        rates_df = pd.read_csv(rates_file)
    except Exception as e:
        print(f"Error loading files. Ensure '{invoices_file}' and '{rates_file}' are in the folder. Details: {e}")
        return

    # Ensure date columns are formatted for matching if needed
    invoices_df['invoice_date'] = pd.to_datetime(invoices_df['invoice_date'])
    rates_df['effective_from'] = pd.to_datetime(rates_df['effective_from'])
    rates_df['effective_to'] = pd.to_datetime(rates_df['effective_to'])

    findings = []
    warnings = []
    seen_shipments = set() # Used for catching duplicate billing

    # 2. Check every invoice
    for index, inv in invoices_df.iterrows():
        inv_id = inv['invoice_no']
        carrier = inv['carrier']
        origin = inv['origin']
        destination = inv['destination']
        service = inv['service']
        shipment_ref = inv['shipment_ref']
        
        billed_weight = float(inv['weight_kg'])
        billed_rate = float(inv['rate_per_kg_billed'])
        billed_fuel_pct = float(inv['fuel_surcharge_pct'])
        billed_total = float(inv['total_charge'])

        # Data-quality check: does the invoice add up internally?
        calc_base = round(billed_weight * billed_rate, 2)
        calc_total = round(calc_base * (1 + (billed_fuel_pct / 100.0)), 2)
        if abs(calc_base - float(inv['base_charge'])) > 0.01 or abs(calc_total - billed_total) > 0.01:
            warnings.append(f"Invoice figures do not add up for {inv_id}: review manually.")

        # --- Check 1: Duplicate Billing (same shipment billed twice) ---
        if shipment_ref in seen_shipments:
            findings.append({
                'invoice_no': inv_id,
                'carrier': carrier,
                'issue_type': 'Duplicate Billing',
                'overcharge_amount': billed_total,
                'notes': f'Shipment reference {shipment_ref} was billed more than once.'
            })
            continue
        else:
            seen_shipments.add(shipment_ref)

        # Find matching contract rule for this lane and carrier (active on invoice date)
        inv_date = inv['invoice_date']
        contract_match = rates_df[
            (rates_df['carrier'] == carrier) & 
            (rates_df['origin'] == origin) &
            (rates_df['destination'] == destination) &
            (rates_df['service'] == service) &
            (rates_df['effective_from'] <= inv_date) &
            (rates_df['effective_to'] >= inv_date)
        ]

        if contract_match.empty:
            findings.append({
                'invoice_no': inv_id,
                'carrier': carrier,
                'issue_type': 'No Contract Found',
                'overcharge_amount': 0.00,
                'notes': 'No matching active contract found for this exact lane/service. Manual review required.'
            })
            continue

        # Extract agreed contract terms
        agreed_rate = float(contract_match.iloc[0]['contract_rate_per_kg'])
        agreed_fuel_cap = float(contract_match.iloc[0]['fuel_surcharge_cap_pct'])

        # --- Check 2 & 3: Rate & Fuel Overcharge Calculations ---
        expected_base_cost = billed_weight * agreed_rate
        
        # Rate variance calculation
        rate_variance = 0.0
        if billed_rate > agreed_rate:
            rate_variance = billed_weight * (billed_rate - agreed_rate)

        # Fuel variance calculation (accounting for inflated base if applicable)
        fuel_variance = 0.0
        if billed_fuel_pct > agreed_fuel_cap:
            base_for_fuel = expected_base_cost if billed_rate <= agreed_rate else (billed_weight * billed_rate)
            allowed_fuel_amount = base_for_fuel * (agreed_fuel_cap / 100.0)
            billed_fuel_amount = base_for_fuel * (billed_fuel_pct / 100.0)
            fuel_variance = billed_fuel_amount - allowed_fuel_amount

        total_variance = round(rate_variance + fuel_variance, 2)

        if total_variance > 0:
            issue_desc = []
            if billed_rate > agreed_rate:
                issue_desc.append(f"Rate billed at {billed_rate}, contract is {agreed_rate}")
            if billed_fuel_pct > agreed_fuel_cap:
                issue_desc.append(f"Fuel surcharge billed at {billed_fuel_pct}%, contract cap is {agreed_fuel_cap}%")
                
            findings.append({
                'invoice_no': inv_id,
                'carrier': carrier,
                'issue_type': 'Rate / Fuel Overcharge',
                'overcharge_amount': total_variance,
                'notes': " | ".join(issue_desc)
            })

    # 3. Output the Findings Report
    findings_df = pd.DataFrame(findings)
    if not findings_df.empty:
        print("[+] Audit Complete! Discrepancies Found:")
        print(findings_df.to_string(index=False))
        
        total_leakage = findings_df['overcharge_amount'].sum()
        print(f"\n========================================")
        print(f" TOTAL RECOVERABLE LEAKAGE: ${total_leakage:,.2f}")
        print(f"========================================")
        
        findings_df.to_csv('audit_report_output.csv', index=False)
        print("\nReport exported successfully to 'audit_report_output.csv'.")
    else:
        print("[+] Audit Complete. No errors found.")
        
    if warnings:
        print("\n--- Data Quality Warnings ---")
        for w in warnings:
            print(f"- {w}")

# Run the audit on your downloaded files
run_freight_audit('sample_invoices.csv', 'carrier_rates.csv')