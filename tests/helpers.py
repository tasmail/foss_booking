"""Small helpers shared by the unit tests."""


class Meta:
	def get_label(self, fieldname):
		return fieldname.replace("_", " ").capitalize()


class Row(dict):
	"""A child row or a document stand-in: `row.field` and `row.get("field")` both work; a missing field is None."""

	meta = Meta()
	__getattr__ = dict.get
