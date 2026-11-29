from __future__ import annotations

import unittest

from core.config import select_linkedin_queries, select_queries

QUERY_CONFIG = {
    "categories": {
        "data": ["Data Analyst", "Product Analyst"],
        "web_analytics": ["Web Analyst"],
        "crypto": ["Crypto Analyst"],
        "quant": ["Quant Analyst"],
    },
    "linkedin_categories": ["data", "web_analytics"],
}


class LinkedInQueryTests(unittest.TestCase):
    def test_linkedin_searches_only_its_categories(self) -> None:
        # With every category LinkedIn split --limit across all queries, one
        # link each; the narrow categories had produced almost nothing.
        queries = select_queries(QUERY_CONFIG, None)
        selected = select_linkedin_queries(queries, QUERY_CONFIG, None)
        self.assertEqual([item["query"] for item in selected], ["Data Analyst", "Product Analyst", "Web Analyst"])

    def test_explicit_query_is_searched_as_given(self) -> None:
        queries = select_queries(QUERY_CONFIG, "Crypto Analyst")
        self.assertEqual(select_linkedin_queries(queries, QUERY_CONFIG, "Crypto Analyst"), queries)

    def test_config_without_linkedin_categories_keeps_every_query(self) -> None:
        config = {"categories": QUERY_CONFIG["categories"]}
        queries = select_queries(config, None)
        self.assertEqual(select_linkedin_queries(queries, config, None), queries)


if __name__ == "__main__":
    unittest.main()
