# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 68: Meter Profile's display type in words; the API still sends the phone its code."""

import frappe

LABELS = {"LCD_7SEG": "LCD seven-segment", "LED_7SEG": "LED seven-segment", "LCD_DOT_MATRIX": "LCD dot matrix", "MECHANICAL": "Mechanical dial"}


def execute():
	for code, label in LABELS.items():
		frappe.db.sql("update `tabMeter Profile` set display_technology = %s where display_technology = %s", (label, code))
