from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from bookmarks.models import Bookmark, Tag
from bookmarks.tests.helpers import (
    BookmarkFactoryMixin,
    BookmarkHtmlTag,
    ImportTestMixin,
    disable_logging,
)


class SettingsImportViewTestCase(TestCase, BookmarkFactoryMixin, ImportTestMixin):
    def setUp(self) -> None:
        user = self.get_or_create_test_user()
        self.client.force_login(user)

    def assertSuccessMessage(self, response, message: str):
        self.assertInHTML(
            f"""
            <div class="toast toast-success mb-4">{message}</div>
        """,
            response.content.decode("utf-8"),
        )

    def assertNoSuccessMessage(self, response):
        self.assertNotContains(response, '<div class="toast toast-success mb-4">')

    def assertErrorMessage(self, response, message: str):
        self.assertInHTML(
            f"""
            <div class="toast toast-error mb-4">{message}</div>
        """,
            response.content.decode("utf-8"),
        )

    def assertNoErrorMessage(self, response):
        self.assertNotContains(response, '<div class="toast toast-error mb-4">')

    def test_should_import_successfully(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com/1", title="test 1", tags="tag1"),
            BookmarkHtmlTag(href="https://example.com/2", title="test 2", tags="tag2"),
            BookmarkHtmlTag(href="https://example.com/3", title="test 3", tags="tag3"),
        ]
        import_html = self.render_html(tags=html_tags)

        import_file = SimpleUploadedFile(
            "bookmarks.html",
            import_html.encode("utf-8"),
            content_type="text/html",
        )
        response = self.client.post(
            reverse("linkding:settings.import"),
            {"import_file": import_file},
            follow=True,
        )

        self.assertRedirects(response, reverse("linkding:settings.general"))
        self.assertSuccessMessage(response, "Bookmarks imported: 3 added.")
        self.assertNoErrorMessage(response)
        self.assertEqual(Bookmark.objects.count(), 3)

    def test_should_check_authentication(self):
        self.client.logout()
        response = self.client.get(reverse("linkding:settings.import"), follow=True)

        self.assertRedirects(
            response, reverse("login") + "?next=" + reverse("linkding:settings.import")
        )

    def test_should_show_hint_if_there_is_no_file(self):
        response = self.client.post(reverse("linkding:settings.import"), follow=True)

        self.assertRedirects(response, reverse("linkding:settings.general"))
        self.assertNoSuccessMessage(response)
        self.assertErrorMessage(response, "Please select a file to import.")

    @disable_logging
    def test_should_show_hint_if_import_raises_exception(self):
        invalid_content = bytes([0xFF, 0xFE, 0xFD])
        import_file = SimpleUploadedFile(
            "invalid.png",
            invalid_content,
            content_type="image/png",
        )
        response = self.client.post(
            reverse("linkding:settings.import"),
            {"import_file": import_file},
            follow=True,
        )

        self.assertRedirects(response, reverse("linkding:settings.general"))
        self.assertNoSuccessMessage(response)
        self.assertErrorMessage(response, "An error occurred during bookmark import.")

    @disable_logging
    def test_should_show_respective_hints_if_not_all_bookmarks_were_imported_successfully(
        self,
    ):
        html_tags = [
            BookmarkHtmlTag(href="invalid-date", title="invalid", tags="tag1", add_date="invaliddate"),
            BookmarkHtmlTag(href="https://example.com/2", title="valid 1", tags="tag2"),
            BookmarkHtmlTag(href="https://example.com/3", title="valid 2", tags="tag3"),
        ]
        import_html = self.render_html(tags=html_tags)

        import_file = SimpleUploadedFile(
            "bookmarks.html",
            import_html.encode("utf-8"),
            content_type="text/html",
        )
        response = self.client.post(
            reverse("linkding:settings.import"),
            {"import_file": import_file},
            follow=True,
        )

        self.assertRedirects(response, reverse("linkding:settings.general"))
        self.assertSuccessMessage(response, "Bookmarks imported: 2 added.")
        self.assertErrorMessage(
            response,
            "1 bookmarks could not be imported. Please check the logs for more details.",
        )

    def test_should_respect_map_private_flag_option(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com/1", title="test 1", private=False),
            BookmarkHtmlTag(href="https://example.com/2", title="test 2", private=False),
            BookmarkHtmlTag(href="https://example.com/3", title="test 3", private=False),
        ]
        import_html = self.render_html(tags=html_tags)

        import_file = SimpleUploadedFile(
            "bookmarks.html",
            import_html.encode("utf-8"),
            content_type="text/html",
        )
        self.client.post(
            reverse("linkding:settings.import"),
            {"import_file": import_file},
            follow=True,
        )

        self.assertEqual(Bookmark.objects.count(), 3)
        self.assertEqual(Bookmark.objects.all()[0].shared, False)
        self.assertEqual(Bookmark.objects.all()[1].shared, False)
        self.assertEqual(Bookmark.objects.all()[2].shared, False)

        Bookmark.objects.all().delete()

        import_file2 = SimpleUploadedFile(
            "bookmarks.html",
            import_html.encode("utf-8"),
            content_type="text/html",
        )
        self.client.post(
            reverse("linkding:settings.import"),
            {"import_file": import_file2, "map_private_flag": "on"},
            follow=True,
        )

        self.assertEqual(Bookmark.objects.count(), 3)
        self.assertEqual(Bookmark.objects.all()[0].shared, True)
        self.assertEqual(Bookmark.objects.all()[1].shared, True)
        self.assertEqual(Bookmark.objects.all()[2].shared, True)

    def test_should_show_detailed_stats_in_success_message(self):
        self.setup_bookmark(url="https://existing.com", title="Existing", tags=[self.setup_tag(name="old-tag")])

        html_tags = [
            BookmarkHtmlTag(href="https://new.com", title="New", tags="new-tag"),
            BookmarkHtmlTag(href="https://existing.com/", title="Existing Updated", tags="merged-tag"),
            BookmarkHtmlTag(href="", title="Empty URL", tags="skipped-tag"),
        ]
        import_html = self.render_html(tags=html_tags)

        import_file = SimpleUploadedFile(
            "bookmarks.html",
            import_html.encode("utf-8"),
            content_type="text/html",
        )
        response = self.client.post(
            reverse("linkding:settings.import"),
            {"import_file": import_file},
            follow=True,
        )

        self.assertRedirects(response, reverse("linkding:settings.general"))

        response_content = response.content.decode("utf-8")
        self.assertIn("1 added", response_content)
        self.assertIn("1 merged", response_content)
        self.assertIn("1 skipped", response_content)

        self.assertEqual(Bookmark.objects.count(), 2)

    def test_mixed_import_scenario_with_all_stats(self):
        self.setup_bookmark(url="https://existing.com", title="Existing")
        self.setup_bookmark(url="https://other.com", title="Other")

        html_tags = [
            BookmarkHtmlTag(href="https://new1.com", title="New 1", tags="tag1"),
            BookmarkHtmlTag(href="https://new2.com", title="New 2", tags="tag2"),
            BookmarkHtmlTag(href="https://existing.com/", title="Existing Update", tags="tag3"),
            BookmarkHtmlTag(href="https://other.com/", title="Other Update", tags="tag4"),
            BookmarkHtmlTag(href="", title="Empty 1", tags="empty-tag"),
            BookmarkHtmlTag(href="  ", title="Empty 2", tags="empty-tag2"),
        ]
        import_html = self.render_html(tags=html_tags)

        import_file = SimpleUploadedFile(
            "bookmarks.html",
            import_html.encode("utf-8"),
            content_type="text/html",
        )
        response = self.client.post(
            reverse("linkding:settings.import"),
            {"import_file": import_file},
            follow=True,
        )

        response_content = response.content.decode("utf-8")
        self.assertIn("2 added", response_content)
        self.assertIn("2 merged", response_content)
        self.assertIn("2 skipped", response_content)

        self.assertEqual(Bookmark.objects.count(), 4)

    @disable_logging
    def test_should_not_create_tags_for_empty_or_invalid_urls(self):
        html_tags = [
            BookmarkHtmlTag(href="https://valid.com", title="Valid", tags="valid-tag"),
            BookmarkHtmlTag(href="", title="Empty URL", tags="empty-tag"),
            BookmarkHtmlTag(href="invalid-url", title="Invalid URL", tags="invalid-tag"),
        ]
        import_html = self.render_html(tags=html_tags)

        import_file = SimpleUploadedFile(
            "bookmarks.html",
            import_html.encode("utf-8"),
            content_type="text/html",
        )
        self.client.post(
            reverse("linkding:settings.import"),
            {"import_file": import_file},
            follow=True,
        )

        tag_names = [tag.name for tag in Tag.objects.all()]
        self.assertIn("valid-tag", tag_names)
        self.assertNotIn("empty-tag", tag_names)
        self.assertNotIn("invalid-tag", tag_names)

        valid_bookmark = Bookmark.objects.get(url_normalized="https://valid.com")
        valid_tag_names = [tag.name for tag in valid_bookmark.tags.all()]
        self.assertIn("valid-tag", valid_tag_names)
