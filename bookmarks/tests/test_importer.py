from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from bookmarks.models import Bookmark, Tag, parse_tag_string
from bookmarks.services import tasks
from bookmarks.services.importer import ImportOptions, import_netscape_html
from bookmarks.tests.helpers import (
    BookmarkFactoryMixin,
    BookmarkHtmlTag,
    ImportTestMixin,
    disable_logging,
)
from bookmarks.utils import parse_timestamp


class ImporterTestCase(TestCase, BookmarkFactoryMixin, ImportTestMixin):
    def assertBookmarksImported(self, html_tags: list[BookmarkHtmlTag]):
        for html_tag in html_tags:
            bookmark = Bookmark.objects.get(url=html_tag.href)
            self.assertIsNotNone(bookmark)

            self.assertEqual(bookmark.title, html_tag.title)
            self.assertEqual(bookmark.description, html_tag.description)
            self.assertEqual(bookmark.date_added, parse_timestamp(html_tag.add_date))
            self.assertEqual(
                bookmark.date_modified, parse_timestamp(html_tag.last_modified)
            )
            self.assertEqual(bookmark.unread, html_tag.to_read)
            self.assertEqual(bookmark.shared, not html_tag.private)

            tag_names = parse_tag_string(html_tag.tags)

            for tag_name in tag_names:
                tag = next(
                    (tag for tag in bookmark.tags.all() if tag.name == tag_name), None
                )
                self.assertIsNotNone(tag)

    def test_import(self):
        html_tags = [
            BookmarkHtmlTag(
                href="https://example.com",
                title="Example title",
                description="Example description",
                add_date="1",
                last_modified="11",
                tags="example-tag",
            ),
            BookmarkHtmlTag(
                href="https://example.com/foo",
                title="Foo title",
                description="",
                add_date="2",
                last_modified="22",
                tags="",
            ),
            BookmarkHtmlTag(
                href="https://example.com/bar",
                title="Bar title",
                description="Bar description",
                add_date="3",
                last_modified="33",
                tags="bar-tag, other-tag",
            ),
            BookmarkHtmlTag(
                href="https://example.com/baz",
                title="Baz title",
                description="Baz description",
                add_date="4",
                last_modified="44",
                to_read=True,
            ),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 4)
        self.assertEqual(result.added, 4)
        self.assertEqual(result.merged, 0)
        self.assertEqual(result.skipped, 0)
        self.assertEqual(result.failed, 0)
        self.assertEqual(result.success, 4)

        bookmarks = Bookmark.objects.all()
        self.assertEqual(len(bookmarks), 4)
        self.assertBookmarksImported(html_tags)

    def test_synchronize_merge_semantics(self):
        initial_html_tags = [
            BookmarkHtmlTag(
                href="https://example.com",
                title="Example title",
                description="Example description",
                add_date="1",
                last_modified="11",
                tags="example-tag",
            ),
            BookmarkHtmlTag(
                href="https://example.com/foo",
                title="Foo title",
                description="",
                add_date="2",
                last_modified="22",
                tags="",
            ),
            BookmarkHtmlTag(
                href="https://example.com/bar",
                title="Bar title",
                description="Bar description",
                add_date="3",
                last_modified="33",
                tags="bar-tag, other-tag",
            ),
            BookmarkHtmlTag(
                href="https://example.com/unread",
                title="Unread title",
                description="Unread description",
                add_date="4",
                last_modified="44",
                to_read=True,
            ),
            BookmarkHtmlTag(
                href="https://example.com/private",
                title="Private title",
                description="Private description",
                add_date="5",
                last_modified="55",
                private=True,
            ),
        ]
        import_html = self.render_html(tags=initial_html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        bookmarks = Bookmark.objects.all()
        self.assertEqual(len(bookmarks), 5)
        self.assertBookmarksImported(initial_html_tags)

        updated_html_tags = [
            BookmarkHtmlTag(
                href="https://example.com",
                title="Updated Example title",
                description="Updated Example description",
                add_date="111",
                last_modified="1111",
                tags="updated-example-tag",
            ),
            BookmarkHtmlTag(
                href="https://example.com/foo",
                title="Updated Foo title",
                description="Updated Foo description",
                add_date="222",
                last_modified="2222",
                tags="new-tag",
            ),
            BookmarkHtmlTag(
                href="https://example.com/bar",
                title="Updated Bar title",
                description="Updated Bar description",
                add_date="333",
                last_modified="3333",
                tags="updated-bar-tag, updated-other-tag",
            ),
            BookmarkHtmlTag(
                href="https://example.com/unread",
                title="Unread title",
                description="Unread description",
                add_date="3",
                last_modified="3",
                to_read=False,
            ),
            BookmarkHtmlTag(
                href="https://example.com/private",
                title="Private title",
                description="Private description",
                add_date="4",
                last_modified="4",
                private=False,
            ),
            BookmarkHtmlTag(
                href="https://baz.com",
                add_date="444",
                last_modified="4444",
                tags="baz-tag",
            ),
        ]

        import_html = self.render_html(tags=updated_html_tags)
        result = import_netscape_html(
            import_html,
            self.get_or_create_test_user(),
            ImportOptions(map_private_flag=True),
        )

        self.assertEqual(result.total, 6)
        self.assertEqual(result.added, 1)
        self.assertEqual(result.merged, 5)
        self.assertEqual(result.failed, 0)
        self.assertEqual(result.success, 6)

        bookmarks = Bookmark.objects.all()
        self.assertEqual(len(bookmarks), 6)

        bookmark1 = Bookmark.objects.get(url_normalized="https://example.com")
        self.assertEqual(bookmark1.title, "Example title")
        self.assertEqual(bookmark1.description, "Example description")
        bookmark1_tag_names = [tag.name for tag in bookmark1.tags.all()]
        self.assertIn("example-tag", bookmark1_tag_names)
        self.assertIn("updated-example-tag", bookmark1_tag_names)

        bookmark2 = Bookmark.objects.get(url_normalized="https://example.com/foo")
        self.assertEqual(bookmark2.title, "Foo title")
        self.assertEqual(bookmark2.description, "")
        bookmark2_tag_names = [tag.name for tag in bookmark2.tags.all()]
        self.assertIn("new-tag", bookmark2_tag_names)

        bookmark3 = Bookmark.objects.get(url_normalized="https://example.com/bar")
        self.assertEqual(bookmark3.title, "Bar title")
        self.assertEqual(bookmark3.description, "Bar description")
        bookmark3_tag_names = [tag.name for tag in bookmark3.tags.all()]
        self.assertIn("bar-tag", bookmark3_tag_names)
        self.assertIn("other-tag", bookmark3_tag_names)
        self.assertIn("updated-bar-tag", bookmark3_tag_names)
        self.assertIn("updated-other-tag", bookmark3_tag_names)

        bookmark_unread = Bookmark.objects.get(url_normalized="https://example.com/unread")
        self.assertEqual(bookmark_unread.title, "Unread title")
        self.assertTrue(bookmark_unread.unread)

        bookmark_private = Bookmark.objects.get(url_normalized="https://example.com/private")
        self.assertEqual(bookmark_private.title, "Private title")
        self.assertTrue(bookmark_private.shared)

    def test_import_with_some_invalid_bookmarks(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com"),
            BookmarkHtmlTag(href="foo.com"),
            BookmarkHtmlTag(),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 3)
        self.assertEqual(result.added, 1)
        self.assertEqual(result.failed, 1)
        self.assertEqual(result.skipped, 1)
        self.assertEqual(result.success, 1)

        bookmarks = Bookmark.objects.all()
        self.assertEqual(len(bookmarks), 1)

    def test_import_invalid_bookmark_does_not_associate_tags(self):
        html_tags = [
            BookmarkHtmlTag(tags="tag1, tag2, tag3"),
        ]
        import_html = self.render_html(tags=html_tags)
        BookmarkToTagRelationShip = Bookmark.tags.through
        with patch.object(
            BookmarkToTagRelationShip.objects, "bulk_create"
        ) as mock_bulk_create:
            import_netscape_html(import_html, self.get_or_create_test_user())
            self.assertEqual(BookmarkToTagRelationShip.objects.count(), 0)
            mock_bulk_create.assert_not_called()

    def test_empty_url_with_tags_does_not_create_orphan_tags(self):
        html_tags = [
            BookmarkHtmlTag(href="https://valid.com", title="Valid", tags="valid-tag"),
            BookmarkHtmlTag(href="", title="Empty URL", tags="empty-tag"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.added, 1)
        self.assertEqual(result.skipped, 1)

        tag_names = [tag.name for tag in Tag.objects.all()]
        self.assertIn("valid-tag", tag_names)
        self.assertNotIn("empty-tag", tag_names)

    def test_invalid_url_with_tags_does_not_create_orphan_tags(self):
        html_tags = [
            BookmarkHtmlTag(href="https://valid.com", title="Valid", tags="valid-tag"),
            BookmarkHtmlTag(href="invalid-url", title="Invalid URL", tags="invalid-tag"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.added, 1)
        self.assertEqual(result.failed, 1)

        tag_names = [tag.name for tag in Tag.objects.all()]
        self.assertIn("valid-tag", tag_names)
        self.assertNotIn("invalid-tag", tag_names)

    def test_only_valid_bookmarks_get_tags_created(self):
        html_tags = [
            BookmarkHtmlTag(href="https://valid1.com", tags="tag1"),
            BookmarkHtmlTag(href="", tags="empty-tag"),
            BookmarkHtmlTag(href="https://valid2.com", tags="tag2"),
            BookmarkHtmlTag(href="invalid", tags="invalid-tag"),
            BookmarkHtmlTag(href="https://valid3.com", tags="tag3"),
        ]
        import_html = self.render_html(tags=html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        tag_names = [tag.name for tag in Tag.objects.all()]
        self.assertIn("tag1", tag_names)
        self.assertIn("tag2", tag_names)
        self.assertIn("tag3", tag_names)
        self.assertNotIn("empty-tag", tag_names)
        self.assertNotIn("invalid-tag", tag_names)

    def test_duplicate_urls_in_same_html_share_tags(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", tags="tag1"),
            BookmarkHtmlTag(href="https://example.com/", tags="tag2"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.added, 1)
        self.assertEqual(result.merged, 1)

        bookmark = Bookmark.objects.get(url_normalized="https://example.com")
        tag_names = [tag.name for tag in bookmark.tags.all()]
        self.assertIn("tag1", tag_names)
        self.assertIn("tag2", tag_names)

    def test_import_tags(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", tags="tag1"),
            BookmarkHtmlTag(href="https://foo.com", tags="tag2"),
            BookmarkHtmlTag(href="https://bar.com", tags="tag3"),
        ]
        import_html = self.render_html(tags=html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(Tag.objects.count(), 3)

    def test_create_missing_tags(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", tags="tag1"),
            BookmarkHtmlTag(href="https://foo.com", tags="tag2"),
            BookmarkHtmlTag(href="https://bar.com", tags="tag3"),
        ]
        import_html = self.render_html(tags=html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        html_tags.append(BookmarkHtmlTag(href="https://baz.com", tags="tag4"))
        import_html = self.render_html(tags=html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(Tag.objects.count(), 4)

    def test_create_missing_tags_does_not_duplicate_tags(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", tags="tag1"),
            BookmarkHtmlTag(href="https://foo.com", tags="tag1"),
            BookmarkHtmlTag(href="https://bar.com", tags="tag1"),
        ]
        import_html = self.render_html(tags=html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(Tag.objects.count(), 1)

    def test_should_append_tags_to_bookmark_when_reimporting_with_different_tags(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", tags="tag1"),
        ]
        import_html = self.render_html(tags=html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        html_tags = [
            BookmarkHtmlTag(href="https://example.com", tags="tag2, tag3"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)
        self.assertEqual(Bookmark.objects.all()[0].tags.all().count(), 3)

        bookmark = Bookmark.objects.get(url_normalized="https://example.com")
        tag_names = [tag.name for tag in bookmark.tags.all()]
        self.assertIn("tag1", tag_names)
        self.assertIn("tag2", tag_names)
        self.assertIn("tag3", tag_names)

    @override_settings(USE_TZ=False)
    def test_use_current_date_when_no_add_date(self):
        test_html = self.render_html(
            tags_html="""
            <DT><A HREF="https://example.com">Example.com</A>
            <DD>Example.com
        """
        )

        with patch.object(timezone, "now", return_value=timezone.datetime(2021, 1, 1)):
            import_netscape_html(test_html, self.get_or_create_test_user())

            self.assertEqual(Bookmark.objects.count(), 1)
            self.assertEqual(
                Bookmark.objects.all()[0].date_added, timezone.datetime(2021, 1, 1)
            )

    def test_use_add_date_when_no_last_modified(self):
        test_html = self.render_html(
            tags_html="""
            <DT><A HREF="https://example.com" ADD_DATE="1">Example.com</A>
            <DD>Example.com
        """
        )

        import_netscape_html(test_html, self.get_or_create_test_user())

        self.assertEqual(Bookmark.objects.count(), 1)
        self.assertEqual(Bookmark.objects.all()[0].date_modified, parse_timestamp("1"))

    def test_keep_title_if_imported_bookmark_has_empty_title(self):
        test_html = self.render_html(
            tags=[BookmarkHtmlTag(href="https://example.com", title="Example.com")]
        )
        import_netscape_html(test_html, self.get_or_create_test_user())

        test_html = self.render_html(tags=[BookmarkHtmlTag(href="https://example.com")])
        result = import_netscape_html(test_html, self.get_or_create_test_user())

        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)
        self.assertEqual(Bookmark.objects.all()[0].title, "Example.com")

    def test_keep_description_if_imported_bookmark_has_empty_description(self):
        test_html = self.render_html(
            tags=[
                BookmarkHtmlTag(href="https://example.com", description="Example.com")
            ]
        )
        import_netscape_html(test_html, self.get_or_create_test_user())

        test_html = self.render_html(tags=[BookmarkHtmlTag(href="https://example.com")])
        result = import_netscape_html(test_html, self.get_or_create_test_user())

        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)
        self.assertEqual(Bookmark.objects.all()[0].description, "Example.com")

    def test_replace_whitespace_in_tag_names(self):
        test_html = self.render_html(
            tags_html="""
            <DT><A HREF="https://example.com" TAGS="tag 1, tag 2, tag 3">Example.com</A>
            <DD>Example.com
        """
        )
        import_netscape_html(test_html, self.get_or_create_test_user())

        tags = Tag.objects.all()
        tag_names = [tag.name for tag in tags]

        self.assertListEqual(tag_names, ["tag-1", "tag-2", "tag-3"])

    def test_ignore_long_tag_names(self):
        long_tag = "a" * 65
        valid_tag = "valid-tag"

        test_html = self.render_html(
            tags_html=f"""
            <DT><A HREF="https://example.com" TAGS="{long_tag}, {valid_tag}">Example.com</A>
            <DD>Example.com
        """
        )
        result = import_netscape_html(test_html, self.get_or_create_test_user())

        self.assertEqual(result.success, 1)
        self.assertEqual(result.failed, 0)

        tags = Tag.objects.all()
        self.assertEqual(len(tags), 1)
        self.assertEqual(tags[0].name, valid_tag)

        bookmark = Bookmark.objects.get(url="https://example.com")
        bookmark_tag_names = [tag.name for tag in bookmark.tags.all()]
        self.assertEqual(bookmark_tag_names, [valid_tag])

    @disable_logging
    def test_validate_empty_or_missing_bookmark_url(self):
        test_html = self.render_html(
            tags_html="""
            <DT><A HREF="">Empty URL</A>
            <DD>Empty URL
            <DT><A>Missing URL</A>
            <DD>Missing URL
        """
        )

        import_result = import_netscape_html(test_html, self.get_or_create_test_user())

        self.assertEqual(Bookmark.objects.count(), 0)
        self.assertEqual(import_result.added, 0)
        self.assertEqual(import_result.merged, 0)
        self.assertEqual(import_result.skipped, 2)
        self.assertEqual(import_result.failed, 0)

    def test_generate_normalized_url(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com/?z=1&a=2#"),
            BookmarkHtmlTag(
                href="foo.bar"
            ),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.added, 1)
        self.assertEqual(result.failed, 1)
        self.assertEqual(Bookmark.objects.count(), 1)
        self.assertEqual(
            Bookmark.objects.all()[0].url_normalized, "https://example.com?a=2&z=1"
        )

    def test_private_flag(self):
        test_html = self.render_html(
            tags_html="""
        <DT><A HREF="https://example.com/1" ADD_DATE="1">Example title 1</A>
        <DD>Example description 1</DD>
        <DT><A HREF="https://example.com/2" ADD_DATE="1" PRIVATE="1">Example title 2</A>
        <DD>Example description 2</DD>
        <DT><A HREF="https://example.com/3" ADD_DATE="1" PRIVATE="0">Example title 3</A>
        <DD>Example description 3</DD>
        """
        )
        import_netscape_html(test_html, self.get_or_create_test_user(), ImportOptions())

        self.assertEqual(Bookmark.objects.count(), 3)
        self.assertEqual(Bookmark.objects.all()[0].shared, False)
        self.assertEqual(Bookmark.objects.all()[1].shared, False)
        self.assertEqual(Bookmark.objects.all()[2].shared, False)

        Bookmark.objects.all().delete()
        import_netscape_html(
            test_html,
            self.get_or_create_test_user(),
            ImportOptions(map_private_flag=True),
        )
        bookmark1 = Bookmark.objects.get(url_normalized="https://example.com/1")
        bookmark2 = Bookmark.objects.get(url_normalized="https://example.com/2")
        bookmark3 = Bookmark.objects.get(url_normalized="https://example.com/3")
        self.assertEqual(bookmark1.shared, False)
        self.assertEqual(bookmark2.shared, False)
        self.assertEqual(bookmark3.shared, True)

    def test_archived_state(self):
        test_html = self.render_html(
            tags_html="""
        <DT><A HREF="https://example.com/1" ADD_DATE="1" TAGS="tag1,tag2,linkding:bookmarks.archived">Example title 1</A>
        <DD>Example description 1</DD>
        <DT><A HREF="https://example.com/2" ADD_DATE="1" PRIVATE="1" TAGS="tag1,tag2">Example title 2</A>
        <DD>Example description 2</DD>
        <DT><A HREF="https://example.com/3" ADD_DATE="1" PRIVATE="0">Example title 3</A>
        <DD>Example description 3</DD>
        """
        )
        import_netscape_html(test_html, self.get_or_create_test_user(), ImportOptions())

        self.assertEqual(Bookmark.objects.count(), 3)
        self.assertEqual(Bookmark.objects.all()[0].is_archived, True)
        self.assertEqual(Bookmark.objects.all()[1].is_archived, False)
        self.assertEqual(Bookmark.objects.all()[2].is_archived, False)

        tags = Tag.objects.all()
        self.assertEqual(len(tags), 2)
        self.assertEqual(tags[0].name, "tag1")
        self.assertEqual(tags[1].name, "tag2")

    def test_notes_merge_semantics(self):
        test_html = self.render_html(
            tags_html="""
        <DT><A HREF="https://example.com" ADD_DATE="1">Example title</A>
        <DD>Example description[linkding-notes]Example notes[/linkding-notes]
        """
        )
        import_netscape_html(test_html, self.get_or_create_test_user(), ImportOptions())

        self.assertEqual(Bookmark.objects.count(), 1)
        self.assertEqual(Bookmark.objects.all()[0].description, "Example description")
        self.assertEqual(Bookmark.objects.all()[0].notes, "Example notes")

        test_html = self.render_html(
            tags_html="""
        <DT><A HREF="https://example.com" ADD_DATE="1">Example title</A>
        <DD>Example description[linkding-notes]Updated notes[/linkding-notes]
        """
        )
        result = import_netscape_html(test_html, self.get_or_create_test_user(), ImportOptions())

        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)
        self.assertEqual(Bookmark.objects.all()[0].description, "Example description")
        self.assertEqual(Bookmark.objects.all()[0].notes, "Example notes")

        test_html = self.render_html(
            tags_html="""
        <DT><A HREF="https://example.com" ADD_DATE="1">Example title</A>
        <DD>Example description
        """
        )
        result = import_netscape_html(test_html, self.get_or_create_test_user(), ImportOptions())

        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)
        self.assertEqual(Bookmark.objects.all()[0].description, "Example description")
        self.assertEqual(Bookmark.objects.all()[0].notes, "Example notes")

    def test_schedule_favicon_loading(self):
        user = self.get_or_create_test_user()
        test_html = self.render_html(tags_html="")

        with patch.object(
            tasks, "schedule_bookmarks_without_favicons"
        ) as mock_schedule_bookmarks_without_favicons:
            import_netscape_html(test_html, user)

            mock_schedule_bookmarks_without_favicons.assert_called_once_with(user)

    def test_schedule_preview_loading(self):
        user = self.get_or_create_test_user()
        test_html = self.render_html(tags_html="")

        with patch.object(
            tasks, "schedule_bookmarks_without_previews"
        ) as mock_schedule_bookmarks_without_previews:
            import_netscape_html(test_html, user)

            mock_schedule_bookmarks_without_previews.assert_called_once_with(user)


class ImporterDuplicateInSameHtmlTestCase(TestCase, BookmarkFactoryMixin, ImportTestMixin):
    def test_duplicate_urls_in_same_html_with_trailing_slash(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", title="Without slash", tags="tag1"),
            BookmarkHtmlTag(href="https://example.com/", title="With slash", tags="tag2"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 2)
        self.assertEqual(result.added, 1)
        self.assertEqual(result.merged, 1)
        self.assertEqual(result.skipped, 0)
        self.assertEqual(result.failed, 0)
        self.assertEqual(result.success, 2)

        self.assertEqual(Bookmark.objects.count(), 1)

        bookmark = Bookmark.objects.all()[0]
        self.assertIn(bookmark.title, ["Without slash", "With slash"])

        tag_names = [tag.name for tag in bookmark.tags.all()]
        self.assertIn("tag1", tag_names)
        self.assertIn("tag2", tag_names)

    def test_duplicate_urls_in_same_html_with_different_case(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", title="Lowercase", tags="tag1"),
            BookmarkHtmlTag(href="HTTPS://EXAMPLE.COM", title="Uppercase", tags="tag2"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 2)
        self.assertEqual(result.added, 1)
        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)

        bookmark = Bookmark.objects.all()[0]
        tag_names = [tag.name for tag in bookmark.tags.all()]
        self.assertIn("tag1", tag_names)
        self.assertIn("tag2", tag_names)

    def test_duplicate_urls_in_same_html_with_different_query_params_order(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com?a=1&b=2", title="Order 1", tags="tag1"),
            BookmarkHtmlTag(href="https://example.com?b=2&a=1", title="Order 2", tags="tag2"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 2)
        self.assertEqual(result.added, 1)
        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)

        bookmark = Bookmark.objects.all()[0]
        tag_names = [tag.name for tag in bookmark.tags.all()]
        self.assertIn("tag1", tag_names)
        self.assertIn("tag2", tag_names)

    def test_multiple_duplicates_in_same_html(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", title="First", tags="tag1"),
            BookmarkHtmlTag(href="https://example.com/", title="Second", tags="tag2"),
            BookmarkHtmlTag(href="HTTPS://EXAMPLE.COM", title="Third", tags="tag3"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 3)
        self.assertEqual(result.added, 1)
        self.assertEqual(result.merged, 2)
        self.assertEqual(Bookmark.objects.count(), 1)

        bookmark = Bookmark.objects.all()[0]
        tag_names = [tag.name for tag in bookmark.tags.all()]
        self.assertIn("tag1", tag_names)
        self.assertIn("tag2", tag_names)
        self.assertIn("tag3", tag_names)

    def test_mixed_new_and_duplicate_in_same_html(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", title="Example", tags="tag1"),
            BookmarkHtmlTag(href="https://example.com/", title="Example Duplicate", tags="tag2"),
            BookmarkHtmlTag(href="https://other.com", title="Other", tags="other-tag"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 3)
        self.assertEqual(result.added, 2)
        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 2)

        example_bookmark = Bookmark.objects.get(url_normalized="https://example.com")
        example_tag_names = [tag.name for tag in example_bookmark.tags.all()]
        self.assertIn("tag1", example_tag_names)
        self.assertIn("tag2", example_tag_names)

        other_bookmark = Bookmark.objects.get(url_normalized="https://other.com")
        other_tag_names = [tag.name for tag in other_bookmark.tags.all()]
        self.assertIn("other-tag", other_tag_names)


class ImporterEnhancedTestCase(TestCase, BookmarkFactoryMixin, ImportTestMixin):
    def test_import_result_has_detailed_stats(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", title="Example"),
            BookmarkHtmlTag(href="https://example.com/foo", title="Foo"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 2)
        self.assertEqual(result.added, 2)
        self.assertEqual(result.merged, 0)
        self.assertEqual(result.skipped, 0)
        self.assertEqual(result.failed, 0)
        self.assertEqual(result.success, 2)

    def test_import_duplicate_url_by_normalized_url(self):
        existing_bookmark = self.setup_bookmark(url="https://example.com")

        html_tags = [
            BookmarkHtmlTag(href="https://example.com/", title="Example with trailing slash"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 1)
        self.assertEqual(result.added, 0)
        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)

    def test_import_url_with_different_case(self):
        existing_bookmark = self.setup_bookmark(url="https://example.com")

        html_tags = [
            BookmarkHtmlTag(href="HTTPS://EXAMPLE.COM", title="Uppercase Example"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 1)
        self.assertEqual(result.added, 0)
        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)

    def test_import_url_with_trailing_slash_variations(self):
        existing_bookmark = self.setup_bookmark(url="https://example.com/path/")

        html_tags = [
            BookmarkHtmlTag(href="https://example.com/path", title="No trailing slash"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 1)
        self.assertEqual(result.added, 0)
        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)

    def test_import_url_with_different_query_param_order(self):
        existing_bookmark = self.setup_bookmark(url="https://example.com?a=1&b=2")

        html_tags = [
            BookmarkHtmlTag(href="https://example.com?b=2&a=1", title="Different param order"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 1)
        self.assertEqual(result.added, 0)
        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)

    def test_merge_tags_on_duplicate_import(self):
        tag1 = self.setup_tag(name="tag1")
        existing_bookmark = self.setup_bookmark(url="https://example.com", tags=[tag1])

        html_tags = [
            BookmarkHtmlTag(href="https://example.com", tags="tag2, tag3"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.merged, 1)
        self.assertEqual(Bookmark.objects.count(), 1)

        bookmark = Bookmark.objects.get(url="https://example.com")
        tag_names = [tag.name for tag in bookmark.tags.all()]
        self.assertIn("tag1", tag_names)
        self.assertIn("tag2", tag_names)
        self.assertIn("tag3", tag_names)

    def test_preserve_existing_title_on_merge(self):
        self.setup_bookmark(url="https://example.com", title="Original Title")

        html_tags = [
            BookmarkHtmlTag(href="https://example.com", title="New Title"),
        ]
        import_html = self.render_html(tags=html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        bookmark = Bookmark.objects.get(url_normalized="https://example.com")
        self.assertEqual(bookmark.title, "Original Title")

    def test_preserve_existing_description_on_merge(self):
        self.setup_bookmark(url="https://example.com", description="Original Description")

        html_tags = [
            BookmarkHtmlTag(href="https://example.com", description="New Description"),
        ]
        import_html = self.render_html(tags=html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        bookmark = Bookmark.objects.get(url_normalized="https://example.com")
        self.assertEqual(bookmark.description, "Original Description")

    def test_preserve_existing_notes_on_merge(self):
        self.setup_bookmark(url="https://example.com", notes="Original Notes")

        test_html = self.render_html(
            tags_html="""
            <DT><A HREF="https://example.com">Example</A>
            <DD>Description[linkding-notes]New Notes[/linkding-notes]
        """
        )
        import_netscape_html(test_html, self.get_or_create_test_user())

        bookmark = Bookmark.objects.get(url_normalized="https://example.com")
        self.assertEqual(bookmark.notes, "Original Notes")

    def test_preserve_existing_unread_status_on_merge(self):
        self.setup_bookmark(url="https://example.com", unread=True)

        html_tags = [
            BookmarkHtmlTag(href="https://example.com", to_read=False),
        ]
        import_html = self.render_html(tags=html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        bookmark = Bookmark.objects.get(url_normalized="https://example.com")
        self.assertTrue(bookmark.unread)

    def test_preserve_existing_read_status_on_merge(self):
        self.setup_bookmark(url="https://example.com", unread=False)

        html_tags = [
            BookmarkHtmlTag(href="https://example.com", to_read=True),
        ]
        import_html = self.render_html(tags=html_tags)
        import_netscape_html(import_html, self.get_or_create_test_user())

        bookmark = Bookmark.objects.get(url_normalized="https://example.com")
        self.assertFalse(bookmark.unread)

    def test_skip_empty_urls(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", title="Valid"),
            BookmarkHtmlTag(href="", title="Empty URL"),
            BookmarkHtmlTag(href="  ", title="Whitespace URL"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 3)
        self.assertEqual(result.added, 1)
        self.assertEqual(result.skipped, 2)
        self.assertEqual(Bookmark.objects.count(), 1)

    def test_skip_invalid_urls(self):
        html_tags = [
            BookmarkHtmlTag(href="https://example.com", title="Valid"),
            BookmarkHtmlTag(href="not-a-valid-url", title="Invalid URL"),
            BookmarkHtmlTag(href="http://", title="Missing domain"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 3)
        self.assertEqual(result.added, 1)
        self.assertEqual(result.failed, 2)
        self.assertEqual(Bookmark.objects.count(), 1)

    def test_mixed_import_scenario(self):
        tag1 = self.setup_tag(name="existing-tag")
        self.setup_bookmark(url="https://existing.com", title="Existing", tags=[tag1], unread=True)

        html_tags = [
            BookmarkHtmlTag(href="https://existing.com/", tags="new-tag"),
            BookmarkHtmlTag(href="https://new.com", title="New Bookmark", tags="new-tag2"),
            BookmarkHtmlTag(href="", title="Empty"),
            BookmarkHtmlTag(href="invalid", title="Invalid"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(result.total, 4)
        self.assertEqual(result.added, 1)
        self.assertEqual(result.merged, 1)
        self.assertEqual(result.skipped, 1)
        self.assertEqual(result.failed, 1)
        self.assertEqual(result.success, 2)
        self.assertEqual(Bookmark.objects.count(), 2)

        existing_bookmark = Bookmark.objects.get(url_normalized="https://existing.com")
        self.assertEqual(existing_bookmark.title, "Existing")
        self.assertTrue(existing_bookmark.unread)
        tag_names = [tag.name for tag in existing_bookmark.tags.all()]
        self.assertIn("existing-tag", tag_names)
        self.assertIn("new-tag", tag_names)

    def test_import_result_errors_list(self):
        html_tags = [
            BookmarkHtmlTag(href="", title="Empty"),
            BookmarkHtmlTag(href="invalid-url", title="Invalid"),
        ]
        import_html = self.render_html(tags=html_tags)
        result = import_netscape_html(import_html, self.get_or_create_test_user())

        self.assertEqual(len(result.errors), 2)
