import logging
from dataclasses import dataclass, field

from django.contrib.auth.models import User
from django.db.models import Q
from django.utils import timezone

from bookmarks.models import Bookmark, Tag
from bookmarks.services import tasks
from bookmarks.services.parser import NetscapeBookmark, parse
from bookmarks.utils import normalize_url, parse_timestamp

logger = logging.getLogger(__name__)


@dataclass
class ImportResult:
    total: int = 0
    added: int = 0
    merged: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def success(self):
        return self.added + self.merged


@dataclass
class ImportOptions:
    map_private_flag: bool = False


class TagCache:
    def __init__(self, user: User):
        self.user = user
        self.cache = dict()
        # Init cache with all existing tags for that user
        tags = Tag.objects.filter(owner=user)
        for tag in tags:
            self.put(tag)

    def get(self, tag_name: str):
        tag_name_lowercase = tag_name.lower()
        if tag_name_lowercase in self.cache:
            return self.cache[tag_name_lowercase]
        else:
            return None

    def get_all(self, tag_names: list[str]):
        result = []
        for tag_name in tag_names:
            tag = self.get(tag_name)
            # Tag may not have been created if tag name exceeded maximum length
            # Prevent returning duplicates
            if tag and tag not in result:
                result.append(tag)

        return result

    def put(self, tag: Tag):
        self.cache[tag.name.lower()] = tag


def import_netscape_html(
    html: str, user: User, options: ImportOptions | None = None
) -> ImportResult:
    if options is None:
        options = ImportOptions()
    result = ImportResult()
    import_start = timezone.now()

    try:
        netscape_bookmarks = parse(html)
    except Exception:
        logging.exception("Could not read bookmarks file.")
        raise

    parse_end = timezone.now()
    logger.debug(f"Parse duration: {parse_end - import_start}")

    # Create and cache all tags beforehand
    _create_missing_tags(netscape_bookmarks, user)
    tag_cache = TagCache(user)

    # Split bookmarks to import into batches, to keep memory usage for bulk operations manageable
    batches = _get_batches(netscape_bookmarks, 200)
    for batch in batches:
        _import_batch(batch, user, options, tag_cache, result)

    # Load favicons for newly imported bookmarks
    tasks.schedule_bookmarks_without_favicons(user)
    # Load previews for newly imported bookmarks
    tasks.schedule_bookmarks_without_previews(user)

    end = timezone.now()
    logger.debug(f"Import duration: {end - import_start}")

    return result


def _create_missing_tags(netscape_bookmarks: list[NetscapeBookmark], user: User):
    tag_cache = TagCache(user)
    tags_to_create = []

    for netscape_bookmark in netscape_bookmarks:
        for tag_name in netscape_bookmark.tag_names:
            # Skip tag names that exceed the maximum allowed length
            if len(tag_name) > 64:
                logger.warning(
                    f"Ignoring tag '{tag_name}' (length {len(tag_name)}) as it exceeds maximum length of 64 characters"
                )
                continue

            tag = tag_cache.get(tag_name)
            if not tag:
                tag = Tag(name=tag_name, owner=user)
                tag.date_added = timezone.now()
                tags_to_create.append(tag)
                tag_cache.put(tag)

    Tag.objects.bulk_create(tags_to_create)


def _get_batches(items: list, batch_size: int):
    batches = []
    offset = 0
    num_items = len(items)

    while offset < num_items:
        batch = items[offset : min(offset + batch_size, num_items)]
        if len(batch) > 0:
            batches.append(batch)
        offset = offset + batch_size

    return batches


def _import_batch(
    netscape_bookmarks: list[NetscapeBookmark],
    user: User,
    options: ImportOptions,
    tag_cache: TagCache,
    result: ImportResult,
):
    batch_normalized_urls = [
        normalize_url(bookmark.href) for bookmark in netscape_bookmarks
    ]

    existing_bookmarks = Bookmark.objects.filter(
        owner=user, url_normalized__in=batch_normalized_urls
    )

    existing_bookmarks_by_normalized_url = {
        bookmark.url_normalized: bookmark for bookmark in existing_bookmarks
    }

    bookmarks_to_create = []
    bookmarks_to_update = []
    processed_bookmarks_map = {}

    for netscape_bookmark in netscape_bookmarks:
        result.total = result.total + 1
        try:
            normalized_url = normalize_url(netscape_bookmark.href)

            if not normalized_url:
                result.skipped = result.skipped + 1
                result.errors.append(f"Skipped empty or invalid URL: {netscape_bookmark.href}")
                continue

            existing_bookmark = existing_bookmarks_by_normalized_url.get(normalized_url)

            if not existing_bookmark:
                bookmark = Bookmark(owner=user)
                is_update = False
            else:
                bookmark = existing_bookmark
                is_update = True

            _copy_bookmark_data(netscape_bookmark, bookmark, options, is_update)

            bookmark.clean_fields(exclude=["owner"])

            processed_bookmarks_map[normalized_url] = {
                "bookmark": bookmark,
                "is_update": is_update,
                "netscape_bookmark": netscape_bookmark,
            }

            if is_update:
                bookmarks_to_update.append(bookmark)
                result.merged = result.merged + 1
            else:
                bookmarks_to_create.append(bookmark)
                result.added = result.added + 1

        except Exception as e:
            shortened_bookmark_tag_str = str(netscape_bookmark)[:100] + "..."
            logging.exception("Error importing bookmark: " + shortened_bookmark_tag_str)
            result.failed = result.failed + 1
            result.errors.append(
                f"Failed to import {shortened_bookmark_tag_str}: {str(e)}"
            )

    fields_to_update = [
        "url",
        "url_normalized",
        "date_modified",
        "is_archived",
    ]
    if options.map_private_flag:
        fields_to_update.append("shared")

    if bookmarks_to_update:
        Bookmark.objects.bulk_update(bookmarks_to_update, fields_to_update)

    if bookmarks_to_create:
        Bookmark.objects.bulk_create(bookmarks_to_create)

    all_normalized_urls = list(processed_bookmarks_map.keys())
    all_bookmarks = Bookmark.objects.filter(
        owner=user, url_normalized__in=all_normalized_urls
    )

    bookmarks_by_normalized_url = {
        bookmark.url_normalized: bookmark for bookmark in all_bookmarks
    }

    BookmarkToTagRelationShip = Bookmark.tags.through
    relationships = []

    for normalized_url, data in processed_bookmarks_map.items():
        netscape_bookmark = data["netscape_bookmark"]
        bookmark = bookmarks_by_normalized_url.get(normalized_url)

        if not bookmark:
            shortened_bookmark_tag_str = str(netscape_bookmark)[:100] + "..."
            logging.warning(
                f"Failed to assign tags to the bookmark: {shortened_bookmark_tag_str}. Could not find bookmark by normalized URL."
            )
            continue

        tags = tag_cache.get_all(netscape_bookmark.tag_names)
        for tag in tags:
            relationships.append(BookmarkToTagRelationShip(bookmark=bookmark, tag=tag))

    if relationships:
        BookmarkToTagRelationShip.objects.bulk_create(relationships, ignore_conflicts=True)


def _copy_bookmark_data(
    netscape_bookmark: NetscapeBookmark,
    bookmark: Bookmark,
    options: ImportOptions,
    is_update: bool = False,
):
    bookmark.url = netscape_bookmark.href
    bookmark.url_normalized = normalize_url(bookmark.url)

    if not is_update:
        if netscape_bookmark.date_added:
            bookmark.date_added = parse_timestamp(netscape_bookmark.date_added)
        else:
            bookmark.date_added = timezone.now()

    if netscape_bookmark.date_modified:
        bookmark.date_modified = parse_timestamp(netscape_bookmark.date_modified)
    elif not is_update:
        bookmark.date_modified = bookmark.date_added

    if not is_update:
        bookmark.unread = netscape_bookmark.to_read

    if not is_update or not bookmark.title:
        if netscape_bookmark.title:
            bookmark.title = netscape_bookmark.title

    if not is_update or not bookmark.description:
        if netscape_bookmark.description:
            bookmark.description = netscape_bookmark.description

    if not is_update or not bookmark.notes:
        if netscape_bookmark.notes:
            bookmark.notes = netscape_bookmark.notes

    if options.map_private_flag and not netscape_bookmark.private:
        bookmark.shared = True

    if netscape_bookmark.archived:
        bookmark.is_archived = True
