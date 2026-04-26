import logging
from dataclasses import dataclass, field
from typing import Optional

from django.utils import timezone

from bookmarks.models import Bookmark, User, parse_tag_string
from bookmarks.services import auto_tagging, tasks, website_loader
from bookmarks.services.tags import get_or_create_tags

logger = logging.getLogger(__name__)


@dataclass
class BookmarkCreateContext:
    url: str
    title: Optional[str] = None
    description: Optional[str] = None
    notes: Optional[str] = None
    is_archived: bool = False
    unread: Optional[bool] = None
    shared: Optional[bool] = None
    tag_names: list[str] = field(default_factory=list)
    date_added: Optional[timezone.datetime] = None
    date_modified: Optional[timezone.datetime] = None


@dataclass
class BookmarkUpdateContext:
    url: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    notes: Optional[str] = None
    is_archived: Optional[bool] = None
    unread: Optional[bool] = None
    shared: Optional[bool] = None
    tag_names: Optional[list[str]] = None


@dataclass
class BookmarkCreateOptions:
    disable_html_snapshot: bool = False
    fetch_metadata: bool = False
    use_profile_defaults: bool = False


def _apply_profile_defaults(context: BookmarkCreateContext, user: User):
    if context.unread is None:
        context.unread = user.profile.default_mark_unread
    if context.shared is None:
        context.shared = user.profile.default_mark_shared


def _create_bookmark_internal(
    bookmark: Bookmark,
    tag_string: str,
    current_user: User,
    disable_html_snapshot: bool = False,
    fetch_metadata: bool = False,
    context: Optional[BookmarkCreateContext] = None,
):
    existing_bookmark: Bookmark = Bookmark.query_existing(
        current_user, bookmark.url
    ).first()

    if existing_bookmark is not None:
        if context is not None:
            _apply_context_to_bookmark(context, existing_bookmark)
        else:
            _merge_bookmark_data(bookmark, existing_bookmark)
        return update_bookmark(existing_bookmark, tag_string, current_user)

    if bookmark.title is None:
        bookmark.title = ""
    if bookmark.description is None:
        bookmark.description = ""
    if bookmark.notes is None:
        bookmark.notes = ""

    bookmark.owner = current_user
    if not bookmark.date_added:
        bookmark.date_added = timezone.now()
    if not bookmark.date_modified:
        bookmark.date_modified = timezone.now()
    bookmark.save()
    _update_bookmark_tags(bookmark, tag_string, current_user)
    bookmark.save()
    tasks.create_web_archive_snapshot(current_user, bookmark, False)
    tasks.load_favicon(current_user, bookmark)
    tasks.load_preview_image(current_user, bookmark)
    if (
        current_user.profile.enable_automatic_html_snapshots
        and not disable_html_snapshot
    ):
        tasks.create_html_snapshot(bookmark)

    if fetch_metadata:
        enhance_with_website_metadata(bookmark)

    return bookmark


def create_bookmark_from_context(
    context: BookmarkCreateContext,
    current_user: User,
    options: Optional[BookmarkCreateOptions] = None,
) -> Bookmark:
    if options is None:
        options = BookmarkCreateOptions()

    context_for_merge = BookmarkCreateContext(
        url=context.url,
        title=context.title,
        description=context.description,
        notes=context.notes,
        is_archived=context.is_archived,
        unread=context.unread,
        shared=context.shared,
        tag_names=list(context.tag_names),
        date_added=context.date_added,
        date_modified=context.date_modified,
    )

    if options.use_profile_defaults:
        _apply_profile_defaults(context, current_user)
    else:
        if context.unread is None:
            context.unread = False
        if context.shared is None:
            context.shared = False

    tag_string = ",".join(context.tag_names)

    bookmark = Bookmark(
        url=context.url,
        title=context.title if context.title is not None else "",
        description=context.description if context.description is not None else "",
        notes=context.notes if context.notes is not None else "",
        is_archived=context.is_archived,
        unread=context.unread,
        shared=context.shared,
    )

    if context.date_added:
        bookmark.date_added = context.date_added
    if context.date_modified:
        bookmark.date_modified = context.date_modified

    return _create_bookmark_internal(
        bookmark,
        tag_string,
        current_user,
        disable_html_snapshot=options.disable_html_snapshot,
        fetch_metadata=options.fetch_metadata,
        context=context_for_merge,
    )


def create_bookmark(
    bookmark: Bookmark,
    tag_string: str,
    current_user: User,
    disable_html_snapshot: bool = False,
):
    return _create_bookmark_internal(
        bookmark,
        tag_string,
        current_user,
        disable_html_snapshot=disable_html_snapshot,
        fetch_metadata=False,
    )


def update_bookmark(bookmark: Bookmark, tag_string, current_user: User):
    # Detect URL change
    original_bookmark = Bookmark.objects.get(id=bookmark.id)
    has_url_changed = original_bookmark.url != bookmark.url
    # Update tag list
    _update_bookmark_tags(bookmark, tag_string, current_user)
    # Update dates
    bookmark.date_modified = timezone.now()
    bookmark.save()
    # Update favicon
    tasks.load_favicon(current_user, bookmark)
    # Update preview image
    tasks.load_preview_image(current_user, bookmark)

    if has_url_changed:
        # Update web archive snapshot, if URL changed
        tasks.create_web_archive_snapshot(current_user, bookmark, True)

    return bookmark


def enhance_with_website_metadata(bookmark: Bookmark):
    try:
        metadata = website_loader.load_website_metadata(bookmark.url)
        if not bookmark.title:
            bookmark.title = metadata.title or ""

        if not bookmark.description:
            bookmark.description = metadata.description or ""

        bookmark.save()
    except Exception:
        logger.warning(f"Failed to enhance bookmark with website metadata: {bookmark.url}")


def archive_bookmark(bookmark: Bookmark):
    bookmark.is_archived = True
    bookmark.date_modified = timezone.now()
    bookmark.save()
    return bookmark


def archive_bookmarks(bookmark_ids: [int | str], current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)

    Bookmark.objects.filter(owner=current_user, id__in=sanitized_bookmark_ids).update(
        is_archived=True, date_modified=timezone.now()
    )


def unarchive_bookmark(bookmark: Bookmark):
    bookmark.is_archived = False
    bookmark.date_modified = timezone.now()
    bookmark.save()
    return bookmark


def unarchive_bookmarks(bookmark_ids: [int | str], current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)

    Bookmark.objects.filter(owner=current_user, id__in=sanitized_bookmark_ids).update(
        is_archived=False, date_modified=timezone.now()
    )


def delete_bookmarks(bookmark_ids: [int | str], current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)

    Bookmark.objects.filter(owner=current_user, id__in=sanitized_bookmark_ids).delete()


def tag_bookmarks(bookmark_ids: [int | str], tag_string: str, current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)
    owned_bookmark_ids = Bookmark.objects.filter(
        owner=current_user, id__in=sanitized_bookmark_ids
    ).values_list("id", flat=True)
    tag_names = parse_tag_string(tag_string)
    tags = get_or_create_tags(tag_names, current_user)

    BookmarkToTagRelationShip = Bookmark.tags.through
    relationships = []
    for tag in tags:
        for bookmark_id in owned_bookmark_ids:
            relationships.append(
                BookmarkToTagRelationShip(bookmark_id=bookmark_id, tag=tag)
            )

    # Insert all bookmark -> tag associations at once, should ignore errors if association already exists
    BookmarkToTagRelationShip.objects.bulk_create(relationships, ignore_conflicts=True)
    Bookmark.objects.filter(id__in=owned_bookmark_ids).update(
        date_modified=timezone.now()
    )


def untag_bookmarks(bookmark_ids: [int | str], tag_string: str, current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)
    owned_bookmark_ids = Bookmark.objects.filter(
        owner=current_user, id__in=sanitized_bookmark_ids
    ).values_list("id", flat=True)
    tag_names = parse_tag_string(tag_string)
    tags = get_or_create_tags(tag_names, current_user)

    BookmarkToTagRelationShip = Bookmark.tags.through
    for tag in tags:
        # Remove all bookmark -> tag associations for the owned bookmarks and the current tag
        BookmarkToTagRelationShip.objects.filter(
            bookmark_id__in=owned_bookmark_ids, tag=tag
        ).delete()

    Bookmark.objects.filter(id__in=owned_bookmark_ids).update(
        date_modified=timezone.now()
    )


def mark_bookmarks_as_read(bookmark_ids: [int | str], current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)

    Bookmark.objects.filter(owner=current_user, id__in=sanitized_bookmark_ids).update(
        unread=False, date_modified=timezone.now()
    )


def mark_bookmarks_as_unread(bookmark_ids: [int | str], current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)

    Bookmark.objects.filter(owner=current_user, id__in=sanitized_bookmark_ids).update(
        unread=True, date_modified=timezone.now()
    )


def share_bookmarks(bookmark_ids: [int | str], current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)

    Bookmark.objects.filter(owner=current_user, id__in=sanitized_bookmark_ids).update(
        shared=True, date_modified=timezone.now()
    )


def unshare_bookmarks(bookmark_ids: [int | str], current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)

    Bookmark.objects.filter(owner=current_user, id__in=sanitized_bookmark_ids).update(
        shared=False, date_modified=timezone.now()
    )


def refresh_bookmarks_metadata(bookmark_ids: [int | str], current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)
    owned_bookmarks = Bookmark.objects.filter(
        owner=current_user, id__in=sanitized_bookmark_ids
    )

    for bookmark in owned_bookmarks:
        tasks.refresh_metadata(bookmark)
        tasks.load_preview_image(current_user, bookmark)


def create_html_snapshots(bookmark_ids: list[int | str], current_user: User):
    sanitized_bookmark_ids = _sanitize_id_list(bookmark_ids)
    owned_bookmarks = Bookmark.objects.filter(
        owner=current_user, id__in=sanitized_bookmark_ids
    )

    tasks.create_html_snapshots(owned_bookmarks)


def _merge_bookmark_data(from_bookmark: Bookmark, to_bookmark: Bookmark):
    to_bookmark.title = from_bookmark.title
    to_bookmark.description = from_bookmark.description
    to_bookmark.notes = from_bookmark.notes
    to_bookmark.unread = from_bookmark.unread
    to_bookmark.shared = from_bookmark.shared


def _apply_context_to_bookmark(context: BookmarkCreateContext, bookmark: Bookmark):
    if context.title is not None:
        bookmark.title = context.title
    if context.description is not None:
        bookmark.description = context.description
    if context.notes is not None:
        bookmark.notes = context.notes
    if context.unread is not None:
        bookmark.unread = context.unread
    if context.shared is not None:
        bookmark.shared = context.shared


def _update_bookmark_tags(bookmark: Bookmark, tag_string: str, user: User):
    tag_names = parse_tag_string(tag_string)

    if user.profile.auto_tagging_rules:
        try:
            auto_tag_names = auto_tagging.get_tags(
                user.profile.auto_tagging_rules, bookmark.url
            )
            for auto_tag_name in auto_tag_names:
                if auto_tag_name not in tag_names:
                    tag_names.append(auto_tag_name)
        except Exception as e:
            logger.error(
                f"Failed to auto-tag bookmark. url={bookmark.url}",
                exc_info=e,
            )

    tags = get_or_create_tags(tag_names, user)
    bookmark.tags.set(tags)


def _sanitize_id_list(bookmark_ids: [int | str]) -> [int]:
    # Convert string ids to int if necessary
    return [int(bm_id) if isinstance(bm_id, str) else bm_id for bm_id in bookmark_ids]
