"""Offline test: gflink.py tokens must equal fli 0.11.1's build_tfs_token output.

Golden strings were produced by fli 0.11.1 (fli.search._proto.build_tfs_token) on 2026-12-16.
Run: python3 scripts/test_gflink.py   -> must end with ALL TESTS PASSED
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gflink import tfs_token, booking_url, legs_from_row  # noqa: E402

G_ONEWAY_2LEG = ("CBwQAhpgEgoyMDI3LTAzLTEwIh8KA0pGSxIKMjAyNy0wMy0xMBoDRFVCKgJFSTIDMTA0Ih8KA0RVQhIKMjAyNy0wMy0xMBoDTEhSKgJFSTID"
                 "MTU4agcIARIDSkZLcgcIARIDTEhSQAFIAXABggELCP___________wGYAQI")
G_RT_BIZ_2A1C = ("CBwQAho_EgoyMDI3LTAzLTEwIh8KA0pGSxIKMjAyNy0wMy0xMBoDTEhSKgJCQTIDMTEyagcIARIDSkZLcgcIARIDTEhSGj8SCjIwMjctMDMt"
                 "MTciHwoDTEhSEgoyMDI3LTAzLTE3GgNKRksqAkJBMgMxMTdqBwgBEgNMSFJyBwgBEgNKRktAAUABQAJIA3ABggELCP___________wGYAQE")
G_ONEWAY_1LEG_URL = ("https://www.google.com/travel/flights/booking?tfs=CBwQAho_EgoyMDI3LTAzLTEwIh8KA0pGSxIKMjAyNy0wMy0xMBoDTEhSKgJC"
                     "QTIDMTEyagcIARIDSkZLcgcIARIDTEhSQAFIAXABggELCP___________wGYAQI&curr=USD")


def main():
    assert tfs_token([("JFK", "2027-03-10", "DUB", "EI", "104"), ("DUB", "2027-03-10", "LHR", "EI", "158")]) == G_ONEWAY_2LEG
    assert tfs_token([("JFK", "2027-03-10", "LHR", "BA", "112")], [("LHR", "2027-03-17", "JFK", "BA", "117")],
                     adults=2, children=1, cabin="business") == G_RT_BIZ_2A1C
    assert booking_url([("JFK", "2027-03-10", "LHR", "BA", "112")], currency="usd") == G_ONEWAY_1LEG_URL
    row = {"flight_numbers": ["EI104", "EI158"],
           "leg_route": [("JFK", "2027-03-10", "DUB"), ("DUB", "2027-03-10", "LHR")]}
    assert tfs_token(legs_from_row(row)) == G_ONEWAY_2LEG
    assert legs_from_row({"flight_numbers": ["BA112"]}) is None
    print("ALL TESTS PASSED")


if __name__ == "__main__":
    main()
