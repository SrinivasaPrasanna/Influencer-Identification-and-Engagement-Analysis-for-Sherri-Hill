import instaloader
import pandas as pd
import time
from tqdm import tqdm
import random
import os

# Initialize Instaloader with valid parameters
L = instaloader.Instaloader(
    sleep=True,
    request_timeout=120,
    max_connection_attempts=3,
    download_comments=False,
    download_geotags=False,
    download_pictures=False,
    download_videos=False,
    download_video_thumbnails=False
)

# Try to load session, otherwise login interactively
try:
    L.load_session_from_file("srinivasaprasanna360")  # Use your username without email domain
    print("Session loaded successfully.")
except FileNotFoundError:
    print("No session file found. Logging in interactively.")
    L.interactive_login("srinivasaprasanna360")  # Use your username without email domain
except Exception as e:
    print(f"Error loading session: {e}. Logging in interactively.")
    L.interactive_login("srinivasaprasanna360")  # Use your username without email domain

# Target source for finding influencers
SOURCE_PROFILE = 'sherrihill'
RELEVANT_HASHTAGS = ['sherrihill', 'sherrihillofficial', 'sherrihildress']  # Multiple hashtags to try


def get_engagement_ratio(post, follower_count):
    """
    Calculates an engagement score for a post.
    For images: (likes + comments*2) / followers
    For reels: (likes + comments*2 + views*0.001) / followers
    Weights comments higher than likes. Adjust formula as needed.
    """
    if follower_count == 0:
        return 0.0

    base_engagement = post.likes + (post.comments * 2)

    if post.is_video:
        try:
            # Try to get views, default to 0 if it fails
            video_views = post.video_view_count if post.video_view_count else 0
            base_engagement += video_views * 0.001  # Weight views lightly
        except AttributeError:
            base_engagement += 0

    return (base_engagement / follower_count) * 100  # Return as a percentage


def extract_post_data(post):
    """Extracts relevant data from a single Instaloader post object."""
    username = post.owner_username

    # Get influencer profile metadata safely
    try:
        profile = instaloader.Profile.from_username(L.context, username)
        followers = profile.followers
        total_posts = profile.mediacount
        following = profile.followees
        is_private = profile.is_private
    except (instaloader.exceptions.ProfileNotExistsException,
            instaloader.exceptions.ConnectionException,
            instaloader.exceptions.QueryReturnedBadRequestException) as e:
        print(f"\nError retrieving profile @{username}: {e}. Skipping.")
        return None
    except Exception as e:
        print(f"\nUnexpected error retrieving profile @{username}: {e}. Skipping.")
        return None

    # Skip if profile is private or data is inaccessible
    if is_private or followers == 0:
        return None

    # Get views for videos
    views = 0
    if post.is_video:
        try:
            views = post.video_view_count
        except AttributeError:
            views = 0  # View count not available

    # Calculate engagement score
    engagement_score = get_engagement_ratio(post, followers)

    post_data = {
        'influencer_username': username,
        'post_reel_link': f"https://www.instagram.com/p/{post.shortcode}/",
        'likes': post.likes,
        'comments': post.comments,
        'views': views,
        'caption': post.caption if post.caption else "",
        'followers': followers,
        'total_posts': total_posts,
        'following': following,
        'engagement_score': round(engagement_score, 4)
    }
    return post_data


# Main scraping function with better error handling
def scrape_sherri_hill_collabs(limit=50):
    """Scrapes posts where Sherri Hill is tagged or relevant hashtags are used."""
    all_posts_data = []

    print(f"[1/3] Attempting to fetch posts from profile @{SOURCE_PROFILE}...")
    try:
        # Method 1: Get posts where Sherri Hill is tagged
        profile = instaloader.Profile.from_username(L.context, SOURCE_PROFILE)
        tagged_posts = profile.get_tagged_posts()

        # Wrap the generator with tqdm for a progress bar, limit to `limit`
        for post in tqdm(tagged_posts, total=min(limit, 50), desc="Scraping tagged posts"):
            if len(all_posts_data) >= limit:
                break
            try:
                post_data = extract_post_data(post)
                if post_data:  # If data was extracted successfully (not private, etc.)
                    all_posts_data.append(post_data)
                time.sleep(random.uniform(5, 15))  # Random delay between requests
            except Exception as e:
                print(f"\nError processing post: {e}. Continuing to next post.")
                time.sleep(30)  # Longer delay on error
                continue

    except Exception as e:
        print(f"\nError accessing tagged posts: {e}. Trying hashtag method instead.")

    # If we haven't reached the limit, try using hashtags
    if len(all_posts_data) < limit:
        print(f"[2/3] Trying hashtag method...")
        remaining = limit - len(all_posts_data)

        for hashtag in RELEVANT_HASHTAGS:
            if len(all_posts_data) >= limit:
                break

            print(f"Searching hashtag #{hashtag}...")
            try:
                hashtag_posts = instaloader.Hashtag.from_name(L.context, hashtag).get_posts()

                for post in tqdm(hashtag_posts, total=remaining, desc=f"Scraping #{hashtag}"):
                    if len(all_posts_data) >= limit:
                        break
                    try:
                        # Check if the post is already in our list from the tagged method
                        if not any(p['post_reel_link'] == f"https://www.instagram.com/p/{post.shortcode}/" for p in
                                   all_posts_data):
                            post_data = extract_post_data(post)
                            if post_data:
                                all_posts_data.append(post_data)
                        time.sleep(random.uniform(5, 15))  # Random delay between requests
                    except Exception as e:
                        print(f"\nError processing post: {e}. Continuing to next post.")
                        time.sleep(30)  # Longer delay on error
                        continue
            except Exception as e:
                print(f"\nError accessing hashtag #{hashtag}: {e}. Trying next hashtag.")
                time.sleep(60)  # Wait a minute before trying next hashtag
                continue

    # If we still haven't reached the limit, try the Sherri Hill profile posts
    if len(all_posts_data) < limit:
        print(f"[3/3] Trying posts from @{SOURCE_PROFILE} profile...")
        remaining = limit - len(all_posts_data)
        try:
            profile = instaloader.Profile.from_username(L.context, SOURCE_PROFILE)
            profile_posts = profile.get_posts()

            for post in tqdm(profile_posts, total=remaining, desc="Scraping profile posts"):
                if len(all_posts_data) >= limit:
                    break
                try:
                    # Check if this is a collaboration post (mentions other users)
                    caption = post.caption or ""
                    if "@" in caption and "sherri" not in caption.lower():
                        post_data = extract_post_data(post)
                        if post_data:
                            all_posts_data.append(post_data)
                    time.sleep(random.uniform(5, 15))  # Random delay between requests
                except Exception as e:
                    print(f"\nError processing post: {e}. Continuing to next post.")
                    time.sleep(30)  # Longer delay on error
                    continue
        except Exception as e:
            print(f"\nError accessing profile posts: {e}.")

    return all_posts_data


# RUN THE SCRAPER
print("Starting Sherri Hill Influencer Scraper")
try:
    influencer_list = scrape_sherri_hill_collabs(limit=50)  # Start with a smaller limit
except Exception as e:
    print(f"Fatal error during scraping: {e}")
    influencer_list = []

# Only proceed if we have data
if influencer_list:
    # CREATE DATAFRAME AND CLEAN DATA
    print("Creating DataFrame and cleaning data...")
    df = pd.DataFrame(influencer_list)

    # Data Cleaning & Standardization
    # Remove any potential duplicates based on post link
    df.drop_duplicates(subset=['post_reel_link'], inplace=True)
    # Ensure numeric columns are integers (NaN filled with 0)
    numeric_cols = ['likes', 'comments', 'views', 'followers', 'total_posts', 'following']
    df[numeric_cols] = df[numeric_cols].apply(pd.to_numeric, errors='coerce').fillna(0).astype(int)
    # Clean caption text: remove extra newlines/whitespace
    df['caption'] = df['caption'].str.replace('\n', ' ').str.strip()

    # ENGAGEMENT-BASED SORTING
    df.sort_values(by='engagement_score', ascending=False, inplace=True)

    # EXPORT TO CSV
    output_filename = 'sherri_hill_influencers.csv'
    df.to_csv(output_filename, index=False)
    print(f"Done! Data for {len(df)} influencers saved to '{output_filename}'.")

    # OPTIONAL: Print a summary of the top 5
    print("\n--- Top 5 Influencers by Engagement Score ---")
    print(df[['influencer_username', 'engagement_score', 'followers', 'likes']].head().to_string(index=False))
else:
    print("No data was collected. Please try again later after waiting for rate limits to reset.")