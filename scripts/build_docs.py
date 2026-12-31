"""Rebuild the generated documents in docs/."""
import _bootstrap  # noqa: F401

from supplysense.docs_gen import write_catalog, write_dictionary, write_quality_report

write_catalog()
write_dictionary()
write_quality_report()
print("docs rebuilt")
