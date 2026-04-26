from django.test import TestCase
from django.urls import reverse
from rest_framework import status

from bookmarks.models import Bookmark
from bookmarks.tests.helpers import (
    BookmarkFactoryMixin,
    BookmarkListTestMixin,
    HtmlTestMixin,
    LinkdingApiTestCase,
)


class SharedBookmarkPermissionsTestCase(
    TestCase, BookmarkFactoryMixin, BookmarkListTestMixin, HtmlTestMixin
):
    def setUp(self):
        self.owner = self.setup_user(
            name="owner", enable_sharing=True, enable_public_sharing=True
        )
        self.other_user = self.setup_user(
            name="otheruser", enable_sharing=True, enable_public_sharing=True
        )

        self.shared_bookmark = self.setup_bookmark(
            user=self.owner,
            shared=True,
            title="Shared Bookmark",
            url="https://shared.example.com",
            description="Shared description",
            notes="Private notes for shared bookmark",
            unread=True,
            is_archived=False,
            tags=[self.setup_tag(name="sharedtag", user=self.owner)],
        )

        self.unshared_bookmark = self.setup_bookmark(
            user=self.owner,
            shared=False,
            title="Unshared Bookmark",
            url="https://unshared.example.com",
            description="Unshared description",
            notes="Private notes for unshared bookmark",
            unread=True,
            is_archived=False,
        )

    def test_guest_cannot_see_unshared_bookmark_in_list(self):
        response = self.client.get(reverse("linkding:bookmarks.shared"))
        self.assertVisibleBookmarks(response, [self.shared_bookmark])
        self.assertInvisibleBookmarks(response, [self.unshared_bookmark])

    def test_guest_cannot_access_unshared_bookmark_details(self):
        url = reverse("linkding:bookmarks.shared") + f"?details={self.unshared_bookmark.id}"
        response = self.client.get(url)
        self.assertNotContains(response, self.unshared_bookmark.title)
        self.assertNotContains(response, "Private notes")

    def test_guest_cannot_guess_unshared_bookmark_url(self):
        url = reverse("linkding:bookmarks.shared") + f"?details={self.unshared_bookmark.id}"
        response = self.client.get(url)
        self.assertNotContains(response, self.unshared_bookmark.title)
        self.assertNotContains(response, self.unshared_bookmark.url)

    def test_guest_sees_only_public_fields_in_shared_bookmark_list(self):
        response = self.client.get(reverse("linkding:bookmarks.shared"))
        html = response.content.decode()

        self.assertContains(response, self.shared_bookmark.title)
        self.assertContains(response, self.shared_bookmark.url)
        self.assertContains(response, self.shared_bookmark.description)
        self.assertContains(response, "sharedtag")

        self.assertNotContains(response, "Private notes")
        self.assertNotContains(response, 'class="unread"')

    def test_guest_cannot_see_shared_bookmark_notes_in_details(self):
        url = reverse("linkding:bookmarks.shared") + f"?details={self.shared_bookmark.id}"
        response = self.client.get(url, headers={"Turbo-Frame": "details-modal"})
        html = response.content.decode()

        self.assertContains(response, self.shared_bookmark.title)
        self.assertContains(response, self.shared_bookmark.url)
        self.assertContains(response, self.shared_bookmark.resolved_description)
        self.assertContains(response, "sharedtag")

        self.assertNotContains(response, "Private notes")
        self.assertNotContains(response, "Files")

    def test_logged_in_non_owner_cannot_see_unshared_bookmark_in_list(self):
        self.client.force_login(self.other_user)
        response = self.client.get(reverse("linkding:bookmarks.shared"))
        self.assertVisibleBookmarks(response, [self.shared_bookmark])
        self.assertInvisibleBookmarks(response, [self.unshared_bookmark])

    def test_logged_in_non_owner_cannot_access_unshared_bookmark_details(self):
        self.client.force_login(self.other_user)
        url = reverse("linkding:bookmarks.shared") + f"?details={self.unshared_bookmark.id}"
        response = self.client.get(url)
        self.assertNotContains(response, self.unshared_bookmark.title)

    def test_logged_in_non_owner_sees_only_public_fields_in_shared_bookmark_list(self):
        self.client.force_login(self.other_user)
        response = self.client.get(reverse("linkding:bookmarks.shared"))
        html = response.content.decode()

        self.assertContains(response, self.shared_bookmark.title)
        self.assertContains(response, self.shared_bookmark.url)
        self.assertContains(response, self.shared_bookmark.description)
        self.assertContains(response, "sharedtag")

        self.assertNotContains(response, "Private notes")
        self.assertNotContains(response, 'class="unread"')

    def test_logged_in_non_owner_cannot_see_shared_bookmark_notes_in_details(self):
        self.client.force_login(self.other_user)
        url = reverse("linkding:bookmarks.shared") + f"?details={self.shared_bookmark.id}"
        response = self.client.get(url, headers={"Turbo-Frame": "details-modal"})
        html = response.content.decode()

        self.assertContains(response, self.shared_bookmark.title)
        self.assertContains(response, self.shared_bookmark.url)
        self.assertContains(response, self.shared_bookmark.resolved_description)
        self.assertContains(response, "sharedtag")

        self.assertNotContains(response, "Private notes")
        self.assertNotContains(response, "Files")

    def test_owner_sees_all_fields_in_shared_bookmark(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("linkding:bookmarks.shared"))
        html = response.content.decode()
        soup = self.make_soup(html)

        self.assertContains(response, self.shared_bookmark.title)
        self.assertContains(response, "Private notes")
        
        bookmark_item = soup.select_one('li[data-bookmark-id="{}"]'.format(self.shared_bookmark.id))
        self.assertIsNotNone(bookmark_item)
        self.assertIn("unread", bookmark_item.get("class", []))

    def test_owner_sees_notes_in_details(self):
        self.client.force_login(self.owner)
        url = reverse("linkding:bookmarks.shared") + f"?details={self.shared_bookmark.id}"
        response = self.client.get(url, headers={"Turbo-Frame": "details-modal"})
        html = response.content.decode()

        self.assertContains(response, "Private notes")
        self.assertContains(response, "Files")


class SharedBookmarkApiPermissionsTestCase(LinkdingApiTestCase, BookmarkFactoryMixin):
    def setUp(self):
        self.owner = self.setup_user(
            name="owner", enable_sharing=True, enable_public_sharing=True
        )
        self.other_user = self.setup_user(
            name="otheruser", enable_sharing=True, enable_public_sharing=True
        )
        self.owner_token = self.setup_api_token(user=self.owner)
        self.other_user_token = self.setup_api_token(user=self.other_user)

        self.shared_bookmark = self.setup_bookmark(
            user=self.owner,
            shared=True,
            title="Shared Bookmark",
            url="https://shared.example.com",
            description="Shared description",
            notes="Private notes for shared bookmark",
            unread=True,
            is_archived=False,
            tags=[self.setup_tag(name="sharedtag", user=self.owner)],
        )

        self.unshared_bookmark = self.setup_bookmark(
            user=self.owner,
            shared=False,
            title="Unshared Bookmark",
            url="https://unshared.example.com",
            description="Unshared description",
            notes="Private notes for unshared bookmark",
        )

    def test_guest_sees_only_public_fields_in_api(self):
        response = self.get(
            reverse("linkding:bookmark-shared"),
            expected_status_code=status.HTTP_200_OK,
        )
        results = response.data["results"]

        self.assertEqual(len(results), 1)
        bookmark_data = results[0]

        self.assertIn("id", bookmark_data)
        self.assertIn("url", bookmark_data)
        self.assertIn("title", bookmark_data)
        self.assertIn("description", bookmark_data)
        self.assertIn("tag_names", bookmark_data)
        self.assertIn("date_added", bookmark_data)

        self.assertNotIn("notes", bookmark_data)
        self.assertNotIn("unread", bookmark_data)
        self.assertNotIn("is_archived", bookmark_data)
        self.assertNotIn("shared", bookmark_data)
        self.assertNotIn("date_modified", bookmark_data)
        self.assertNotIn("web_archive_snapshot_url", bookmark_data)
        self.assertNotIn("favicon_url", bookmark_data)
        self.assertNotIn("preview_image_url", bookmark_data)

    def test_guest_cannot_see_unshared_bookmark_in_api(self):
        response = self.get(
            reverse("linkding:bookmark-shared"),
            expected_status_code=status.HTTP_200_OK,
        )
        urls = [b["url"] for b in response.data["results"]]
        self.assertIn(self.shared_bookmark.url, urls)
        self.assertNotIn(self.unshared_bookmark.url, urls)

    def test_logged_in_non_owner_sees_only_public_fields_in_api(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token " + self.other_user_token.key)
        response = self.get(
            reverse("linkding:bookmark-shared"),
            expected_status_code=status.HTTP_200_OK,
        )
        results = response.data["results"]

        self.assertEqual(len(results), 1)
        bookmark_data = results[0]

        self.assertIn("id", bookmark_data)
        self.assertIn("url", bookmark_data)
        self.assertIn("title", bookmark_data)
        self.assertIn("description", bookmark_data)
        self.assertIn("tag_names", bookmark_data)
        self.assertIn("date_added", bookmark_data)

        self.assertNotIn("notes", bookmark_data)
        self.assertNotIn("unread", bookmark_data)
        self.assertNotIn("is_archived", bookmark_data)

    def test_owner_sees_all_fields_in_api(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token " + self.owner_token.key)
        response = self.get(
            reverse("linkding:bookmark-shared"),
            expected_status_code=status.HTTP_200_OK,
        )
        results = response.data["results"]

        self.assertEqual(len(results), 1)
        bookmark_data = results[0]

        self.assertIn("id", bookmark_data)
        self.assertIn("url", bookmark_data)
        self.assertIn("title", bookmark_data)
        self.assertIn("description", bookmark_data)
        self.assertIn("notes", bookmark_data)
        self.assertIn("unread", bookmark_data)
        self.assertIn("is_archived", bookmark_data)
        self.assertIn("shared", bookmark_data)
        self.assertIn("tag_names", bookmark_data)
        self.assertIn("date_added", bookmark_data)
        self.assertIn("date_modified", bookmark_data)

        self.assertEqual(bookmark_data["notes"], "Private notes for shared bookmark")
        self.assertEqual(bookmark_data["unread"], True)


class UnsharedBookmarkDirectAccessTestCase(TestCase, BookmarkFactoryMixin, HtmlTestMixin):
    def setUp(self):
        self.owner = self.setup_user(
            name="owner", enable_sharing=True, enable_public_sharing=True
        )
        self.other_user = self.setup_user(name="otheruser")

        self.unshared_bookmark = self.setup_bookmark(
            user=self.owner,
            shared=False,
            title="Secret Bookmark",
            url="https://secret.example.com",
            description="Secret description",
            notes="Very secret notes",
        )

    def test_guest_cannot_access_unshared_bookmark_via_direct_url(self):
        url = reverse("linkding:bookmarks.shared") + f"?details={self.unshared_bookmark.id}"
        response = self.client.get(url)
        self.assertNotContains(response, "Secret Bookmark")
        self.assertNotContains(response, "secret.example.com")
        self.assertNotContains(response, "Secret description")
        self.assertNotContains(response, "Very secret notes")

    def test_guest_cannot_access_unshared_bookmark_via_api_detail(self):
        url = reverse("linkding:bookmark-detail", args=[self.unshared_bookmark.id])
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_logged_in_non_owner_cannot_access_unshared_bookmark_via_api_detail(self):
        self.client.force_login(self.other_user)
        url = reverse("linkding:bookmark-detail", args=[self.unshared_bookmark.id])
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_logged_in_non_owner_cannot_access_unshared_bookmark_via_direct_url(self):
        self.client.force_login(self.other_user)
        url = reverse("linkding:bookmarks.shared") + f"?details={self.unshared_bookmark.id}"
        response = self.client.get(url)
        self.assertNotContains(response, "Secret Bookmark")
        self.assertNotContains(response, "secret.example.com")

    def test_owner_can_access_own_unshared_bookmark(self):
        self.client.force_login(self.owner)
        url = reverse("linkding:bookmarks.index") + f"?details={self.unshared_bookmark.id}"
        response = self.client.get(url)
        self.assertContains(response, "Secret Bookmark")
        self.assertContains(response, "Very secret notes")
