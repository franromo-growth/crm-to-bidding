"""Adapters turn a CRM export into the files of the data contract.

The calculation never reads a CRM's own format: it reads `leads.csv`,
`funnel_events.csv` and `deals.csv` as `docs/data_contract.md` describes them.
An adapter is the only code that changes when the CRM does.
"""
