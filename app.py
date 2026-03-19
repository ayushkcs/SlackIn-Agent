import os
import logging
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import re

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from dotenv import load_dotenv
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
import pytz

# Import our custom modules
import db
import linear_api
import openai_api

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Initialize Slack app
app = App(
    token=os.environ.get("SLACK_BOT_TOKEN"),
    signing_secret=os.environ.get("SLACK_SIGNING_SECRET")
)

# Global variables
user_daily_nudges = {}  # Track daily nudges per user: {user_id: {'count': int, 'last_nudge': datetime, 'next_wait': int}}
user_brain_dump_nudges = {}  # Track brain dump nudges per user: {user_id: {'count': int, 'last_nudge': datetime, 'next_wait': int, 'thread_ts': str}}

# Configuration
MAX_DAILY_NUDGES = int(os.getenv('MAX_DAILY_NUDGES', '3'))  # Configurable max nudges per day
TIMEZONE = pytz.timezone(os.getenv('TIMEZONE', 'Asia/Kolkata'))  # Default to IST
DAILY_PROMPT_HOUR = int(os.getenv('DAILY_PROMPT_HOUR', '9'))  # 9 AM by default
DAILY_PROMPT_MINUTES = int(os.getenv('DAILY_PROMPT_MINUTES', '0'))  # 0 minutes by default

# Initialize scheduler
scheduler = BackgroundScheduler(timezone=TIMEZONE)
scheduler.start()

class SlackAgentWorkflow:
    """Main workflow manager for the Slack Agent."""
    
    def __init__(self):
        self.active_new_task_requests = {}  # Track users creating new tasks
        
    def send_task_selection_prompt(self, user_id: str, is_daily_prompt: bool = False):
        """Send task selection prompt to a specific user - unified function for manual and daily prompts."""
        try:
            logger.info(f"Fetching Linear tasks for user {user_id} (daily_prompt={is_daily_prompt})")
            
            # Reset daily nudge count if this is a daily prompt
            if is_daily_prompt:
                user_daily_nudges[user_id] = {
                    'count': 0,
                    'last_nudge': datetime.now(TIMEZONE),
                    'next_wait': 5  # Start with 5 minutes
                }
            
            # Fetch tasks from Linear
            tasks = linear_api.fetch_assigned_tasks(5)
            
            if not tasks:
                message = "🌅 *Good morning!*\n\n" if is_daily_prompt else ""
                message += ("🔍 *No Linear tasks found!*\n\n"
                           "Don't worry! You can still create a LinkedIn post.\n"
                           "Click the button below to create a new post idea, and I'll help you through the process.\n\n"
                           "💡 *Ready to create something amazing?*")
                
                app.client.chat_postMessage(
                    channel=user_id,
                    text=message
                )
                logger.warning(f"No tasks fetched from Linear for user {user_id}")
                return
            
            # Create button blocks for Slack
            blocks = self.create_task_selection_blocks(tasks)
            
            # Different welcome message based on context
            if is_daily_prompt:
                welcome_text = (
                    f"🌅 *Good morning!* Ready to create some amazing LinkedIn content today?\n\n"
                    f"📋 *Here are your top {len(tasks)} Linear tasks for LinkedIn content creation:*\n\n"
                    "👆 Select any task to start the content workflow, or create a new post idea below.\n"
                    "Each task will guide you through: **Brain dump** → **AI Draft** → **Refinement** → **Finalization**"
                )
            else:
                welcome_text = (
                    f"📋 *Here are your top {len(tasks)} Linear tasks for LinkedIn content creation:*\n\n"
                    "👆 Select any task to start the content workflow, or create a new post idea below.\n"
                    "Each task will guide you through: **Brain dump** → **AI Draft** → **Refinement** → **Finalization**"
                )
            
            # Send to the user
            app.client.chat_postMessage(
                channel=user_id,
                text=welcome_text,
                blocks=blocks
            )
            
            # Use nudge system for daily prompts, old reminder for manual prompts
            if is_daily_prompt:
                self.schedule_nudge_reminder(user_id)
            
            logger.info(f"Task selection prompt sent to user: {user_id} with {len(tasks)} tasks")
                
        except Exception as e:
            logger.error(f"Error sending task selection prompt: {e}")
            app.client.chat_postMessage(
                channel=user_id,
                text="❌ *Oops! Something went wrong.*\n\n"
                     "I couldn't fetch your Linear tasks right now. Please try again in a moment, "
                     "or check your Linear integration settings."
            )
    
    def create_task_selection_blocks(self, tasks: List[Dict]) -> List[Dict]:
        """Create Slack blocks for task selection following To Do.md format."""
        blocks = [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "🎯 *Choose an idea to transform into LinkedIn content:*"
                }
            },
            {
                "type": "divider"
            }
        ]
        
        # Add task buttons - each task title becomes a button (following To Do.md format)
        for i, task in enumerate(tasks, 1):
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"{i}. {task['title']}"
                },
                "accessory": {
                    "type": "button",
                    "text": {
                        "type": "plain_text",
                        "text": "Select"
                    },
                    "value": task['id'],
                    "action_id": f"select_task_{task['id']}"
                }
            })
        
        # Add "Create new post" button section
        blocks.extend([
            {
                "type": "divider"
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "💡 *Or start fresh with a new idea:*"
                },
                "accessory": {
                    "type": "button",
                    "text": {
                        "type": "plain_text",
                        "text": "🚀 Create New Post",
                        "emoji": True
                    },
                    "value": "create_new",
                    "action_id": "create_new_post",
                    "style": "danger"  # Make it stand out
                }
            }
        ])
        
        return blocks
    

    
    def start_brain_dump_phase(self, user_id: str, task_id: str, task_title: str) -> Optional[str]:
        """Start the brain dump phase for a selected task with comprehensive guidance."""
        try:
            logger.info(f"Starting brain dump phase for user {user_id}, task: {task_title}")
            
            # Create comprehensive brain dump instructions
            brain_dump_text = (
                f"🧠 *Brain Dump Phase - {task_title}*\n\n"
                f"Let's collect all your thoughts for this LinkedIn post.\n\n"
                f"*Share anything that comes to mind:*\n\n"
                f"💡 Key insights or takeaways.\n"
                f"📊 Statistics, data, or examples.\n"
                f"🔗 Relevant links or resources.\n"
                f"📖 Personal experiences or stories.\n"
                f"🎯 Main points you want to convey.\n"
                f"💭 Random thoughts or ideas.\n\n\n"
                f" "
                f"🚀 *Tips for a great brain dump:*\n\n"
                f"• Don't worry about structure - just dump everything!\n"
                f"• Think about your audience and what they care about.\n"
                f"• Include any specific examples or case studies.\n"
                f"• Consider what questions this might answer.\n\n"
                f" "
                f" "
                f"⏰ *When you're ready to move on, simply type:* `drafting`\n\n"
                f"*Remember:* More content = better AI draft. Don't hold back! ✨"
            )
            
            # Create a new thread for this workflow
            response = app.client.chat_postMessage(
                channel=user_id,
                text=brain_dump_text,
                thread_ts=None  # This will create a new thread
            )
            
            thread_ts = response['ts']
            
            # Save to database
            if db.create_task(thread_ts, task_id, task_title):
                logger.info(f"Successfully created task in database: {task_title} (thread: {thread_ts})")
                
                # Send follow-up encouragement
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="👆 *This is your dedicated brain dump space!* 🧠\n\n"
                         "Start sharing your thoughts above, and I'll capture everything for your LinkedIn post. "
                         "The more you share, the better your AI-generated draft will be!"
                )
                
                # Start brain dump nudges for inactivity
                self.schedule_brain_dump_nudge(user_id, thread_ts)
                
                return thread_ts
            else:
                logger.error("Failed to create task in database")
                app.client.chat_postMessage(
                    channel=user_id,
                    text="❌ *Database Error!* I couldn't save your task. Please try selecting it again."
                )
                return None
                
        except Exception as e:
            logger.error(f"Error starting brain dump phase: {e}")
            app.client.chat_postMessage(
                channel=user_id,
                text="❌ *Something went wrong* starting your brain dump phase. Please try again!"
            )
            return None
    
    def handle_brain_dump_input(self, user_id: str, thread_ts: str, text: str):
        """Handle user input during brain dump phase with enhanced feedback."""
        try:
            # Check if user wants to start drafting
            if text.strip().lower() in ['drafting', 'done']:
                logger.info(f"User {user_id} completed brain dump for thread {thread_ts} - transitioning to drafting")
                
                # Get current brain dump to check if sufficient
                task = db.get_task_by_thread_ts(thread_ts)
                if task and task.get('brain_dump'):
                    brain_dump_length = len(task['brain_dump'].strip())
                    logger.info(f"Brain dump length: {brain_dump_length} characters")
                    
                    # Provide feedback on brain dump quality
                    if brain_dump_length < 50:
                        app.client.chat_postMessage(
                            channel=user_id,
                            thread_ts=thread_ts,
                            text="⚠️ *Quick heads up!* Your brain dump seems quite short.\n\n"
                                 "For a better AI draft, consider adding:\n"
                                 "• More specific examples or stories\n"
                                 "• Key points you want to emphasize\n"
                                 "• Any relevant data or insights\n\n"
                                 "Type `drafting` again when ready, or add more content first! 🚀"
                        )
                        return
                    else:
                        app.client.chat_postMessage(
                            channel=user_id,
                            thread_ts=thread_ts,
                            text="🎉 *Excellent brain dump!* You've provided great material to work with.\n\n"
                                 "Moving to the *Drafting Phase* now..."
                        )
                else:
                    app.client.chat_postMessage(
                        channel=user_id,
                        thread_ts=thread_ts,
                        text="🤔 *Hmm...* I don't see any brain dump content yet.\n\n"
                             "Please share some thoughts, ideas, or notes first, then type `drafting` when ready!"
                    )
                    return
                
                self.transition_to_drafting_phase(user_id, thread_ts)
                return
            
            # Process brain dump content
            content_length = len(text.strip())
            logger.info(f"Processing brain dump input: {content_length} characters for thread {thread_ts}")
            
            # Append brain dump content
            if db.append_brain_dump(thread_ts, text):
                # Stop brain dump nudges since user is active
                self.stop_brain_dump_nudges(user_id)
                
                # Provide encouraging feedback based on content length
                if content_length > 200:
                    acknowledgment = "🔥 *Fantastic addition!* That's exactly the kind of detail that makes great LinkedIn posts."
                elif content_length > 100:
                    acknowledgment = "💪 *Great input!* You're building a solid foundation for your post."
                elif content_length > 50:
                    acknowledgment = "👍 *Nice!* Every idea counts - keep them coming!"
                else:
                    acknowledgment = "✅ *Got it!* Feel free to expand on that thought or add more ideas."
                
                # Send personalized acknowledgment
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text=f"{acknowledgment}\n\n"
                         f"💡 *Keep adding more thoughts, or type `drafting` when ready for the next step!*\n\n"
                         f"🔄 *Navigate anytime:* `braindump` to stay here | `drafting` to move forward"
                )
                
                logger.info(f"Successfully processed brain dump content for thread: {thread_ts}")
            else:
                logger.error("Failed to append brain dump content to database")
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="❌ *Oops!* I couldn't save that input. Please try again - "
                         "your thoughts are important for creating a great LinkedIn post!"
                )
                
        except Exception as e:
            logger.error(f"Error handling brain dump input: {e}")
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="❌ *Something went wrong* processing your input. Please try again!"
            )
    
    def transition_to_drafting_phase(self, user_id: str, thread_ts: str):
        """Transition from brain dump to drafting phase with enhanced guidance."""
        try:
            logger.info(f"Starting transition to drafting phase for thread: {thread_ts}")
            
            # Update status
            db.update_task_status(thread_ts, 'drafting')
            logger.info(f"Updated task status to 'drafting' for thread: {thread_ts}")
            
            # Stop brain dump nudges since user is moving to drafting
            self.stop_brain_dump_nudges(user_id)
            
            # Send transition message
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="🚀 *Drafting Phase Started!*\n\n"
                     "Perfect! I've captured all your thoughts. Now it's time to transform them into a compelling LinkedIn post.\n\n"
                     " "
                     "🎯 *Next Step:* Choose the tone that best fits your message and audience.\n"
                     "• Each tone will shape how your content is presented - from professional insights to engaging stories.\n\n"
                     "• The AI will use your brain dump + chosen tone to create a polished LinkedIn post.\n\n"
            )
            
            # Ask for tone selection
            tone_blocks = self.create_tone_selection_blocks(thread_ts)
            
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="🎭 **Choose your tone:**",
                blocks=tone_blocks
            )
            
            logger.info(f"Successfully transitioned to drafting phase for thread: {thread_ts}")
            
        except Exception as e:
            logger.error(f"Error transitioning to drafting phase: {e}")
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="❌ *Something went wrong* during the transition to drafting. Please try typing `drafting` again."
            )
    
    def create_tone_selection_blocks(self, thread_ts: str) -> List[Dict]:
        """Create enhanced tone selection blocks with descriptions."""
        
        # Enhanced tone options with descriptions
        tone_options = [
            {"name": "Professional", "emoji": "💼", "description": "Authoritative and industry-focused"},
            {"name": "Conversational", "emoji": "💬", "description": "Friendly and approachable"},
            {"name": "Inspirational", "emoji": "✨", "description": "Motivating and uplifting"},
            {"name": "Educational", "emoji": "📚", "description": "Informative and teaching-focused"},
            {"name": "Personal Story", "emoji": "📖", "description": "Narrative and experience-based"},
            {"name": "Data-Driven", "emoji": "📊", "description": "Fact-based and analytical"},
            {"name": "Thought-Provoking", "emoji": "🤔", "description": "Questions and deep insights"},
            {"name": "Humorous", "emoji": "😄", "description": "Light-hearted and engaging"}
        ]
        
        blocks = [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "♫ *Select the tone that best matches your content and audience:*"
                }
            },
            {
                "type": "divider"
            }
        ]
        
        # Create tone selection buttons with descriptions
        for i, tone_option in enumerate(tone_options):
            # Build the button accessory
            button_accessory = {
                "type": "button",
                "text": {
                    "type": "plain_text",
                    "text": f"Use {tone_option['name']}",
                    "emoji": True
                },
                "value": f"{thread_ts}|{tone_option['name']}",
                "action_id": f"select_tone_{tone_option['name'].lower().replace(' ', '_')}"
            }
            
            # Only add style property for the first button (primary)
            if i == 0:
                button_accessory["style"] = "primary"
            
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"{tone_option['emoji']} *{tone_option['name']}*\n_{tone_option['description']}_"
                },
                "accessory": button_accessory
            })
        
        # Add helpful tip
        blocks.extend([
            {
                "type": "divider"
            },
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": "💡 *Tip: Choose the tone that best resonates with your audience and the message you want to convey.*"
                    }
                ]
            }
        ])
        
        return blocks
    
    def generate_draft(self, user_id: str, thread_ts: str, tone: str):
        """Generate LinkedIn post draft using Groq API with enhanced presentation."""
        try:
            logger.info(f"Starting draft generation for thread {thread_ts} with tone: {tone}")
            
            # Get task data
            task = db.get_task_by_thread_ts(thread_ts)
            if not task:
                logger.error(f"Task not found for thread: {thread_ts}")
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="❌ *Database Error!* I can't find your task details. Please try starting over."
                )
                return
            
            # Validate brain dump content
            if not task.get('brain_dump') or len(task['brain_dump'].strip()) < 10:
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="⚠️ *Not enough content!* Please go back and add more to your brain dump, then try selecting a tone again."
                )
                return
            
            # Generate draft
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="✍🏼 *Generating your LinkedIn post... ✨*\n\n"
                     f"🧠 Analyzing your brain dump ({len(task['brain_dump'])} characters).\n"
                     f"🎭 Applying *{tone}* tone.\n"
                     f"🚀 Crafting LinkedIn-optimized content.\n\n"
                     f" "
                     f"*The AI is working its magic...*"
            )
            
            draft = openai_api.generate_linkedin_post_draft(
                title=task['title'],
                brain_dump=task['brain_dump'] or '',
                tone=tone
            )
            
            if draft:
                # Save draft to database
                db.update_draft(thread_ts, draft, tone)
                db.update_task_status(thread_ts, 'finalizing')
                
                # Generate hashtag suggestions and engagement score
                hashtags = openai_api.generate_hashtag_suggestions(draft, task['title'])
                engagement_analysis = openai_api.analyze_engagement_score(draft, task['title'])
                
                # Calculate draft metrics for feedback
                draft_length = len(draft)
                word_count = len(draft.split())
                line_count = len(draft.split('\n'))
                
                # Build engagement score text
                engagement_text = ""
                if engagement_analysis:
                    engagement_text = f"• *Engagement Score:* {engagement_analysis['emoji']} {engagement_analysis['score']}/10 ({engagement_analysis['level']})\n"
                
                # Send comprehensive draft to user
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text=f"🎉 *Your LinkedIn Post Draft is Ready!* 🚀\n\n"
                         f" "
                         f"📊 *Draft Metrics:*\n"
                         f"• *Tone:* {tone}\n"
                         f"• *Length:* {draft_length} characters, {word_count} words\n"
                         f"• *Structure:* {line_count} lines\n"
                         f"{engagement_text}"
                         f"\n"
                         f"✅ *Your LinkedIn Post:*"
                )
                
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text=f"```\n{draft}\n```"
                )
                
                # Send engagement feedback if available
                if engagement_analysis and engagement_analysis.get('feedback'):
                    app.client.chat_postMessage(
                        channel=user_id,
                        thread_ts=thread_ts,
                        text=f"📈 *Engagement Analysis:* {engagement_analysis['emoji']}\n\n"
                             f"_{engagement_analysis['feedback']}_"
                    )
                
                # Send hashtag suggestions if generated successfully
                if hashtags:
                    app.client.chat_postMessage(
                        channel=user_id,
                        thread_ts=thread_ts,
                        text=f"🏷️ *Suggested Hashtags:*\n\n"
                             f"`{hashtags}`\n\n"
                             f"💡 *Copy and paste these hashtags when you publish on LinkedIn for better reach!*"
                    )
                
                # Send next steps guidance
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="🎯 *What's Next?*\n\n"
                         "✏️ Want to revise? \n"
                         " "
                         "🔁 Share specific feedback and I'll refine it:\n\n"
                         "   • _\"Make it more engaging\"_\n"
                         "   • _\"Add more technical details\"_\n"
                         "   • _\"Shorter and punchier\"_\n"
                         "   • _\"Include a call-to-action\"_\n\n"
                         " "
                         "✅ *Ready to finalize?* Type `done` to complete the workflow.\n\n"
                         "🔄 *Navigate back:* `redraft` for new tone | `braindump` to add more ideas\n\n"
                         "💡 *Take your time - great content is worth refining!*"
                )
                
                logger.info(f"Successfully generated draft for thread: {thread_ts} (length: {draft_length})")
                
            else:
                logger.error("Groq API returned empty draft")
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="❌ *Draft Generation Failed!*\n\n"
                         "The AI couldn't generate a draft. This might be due to:\n"
                         "• API rate limits\n"
                         "• Content filtering\n"
                         "• Temporary service issues\n\n"
                         "🔄 *Please try selecting a tone again*, or mention me for help."
                )
                
        except Exception as e:
            logger.error(f"Error generating draft: {e}")
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="❌ *Something Went Wrong!*\n\n"
                     f"I encountered an error while generating your draft.\n\n"
                     f"🔄 *Please try:*\n"
                     f"• Selecting a tone again\n"
                     f"• Mentioning me for help\n"
                     f"• Checking your internet connection\n\n"
                     f"*Error details logged for investigation.*"
            )
    
    def handle_revision_request(self, user_id: str, thread_ts: str, revision_notes: str):
        """Handle user revision requests with enhanced feedback and validation."""
        try:
            logger.info(f"Processing revision request for thread {thread_ts}: {revision_notes[:100]}...")
            
            # Get current task data
            task = db.get_task_by_thread_ts(thread_ts)
            if not task:
                logger.error(f"Task not found for thread: {thread_ts}")
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="❌ *Database Error!* I can't find your task details. Please try typing `done` to finalize or mention me for help."
                )
                return
            
            # Validate revision request
            if len(revision_notes.strip()) < 5:
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="💭 *Could you be more specific?*\n\n"
                         "For better revisions, try being more detailed:\n"
                         "• _\"Make the opening more attention-grabbing\"_\n"
                         "• _\"Add specific metrics or examples\"_\n"
                         "• _\"Make it shorter and more punchy\"_\n"
                         "• _\"Include a stronger call-to-action\"_\n\n"
                         "What would you like me to change? 🤔"
                )
                return
            
            # Send engaging progress message
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text=f"🔄 *Revising Your Draft...*\n\n"
                     f"*Your feedback:* _{revision_notes[:200]}{'...' if len(revision_notes) > 200 else ''}_\n\n"
                     f" "
                     f"🤖 *Processing:*\n"
                     f"• Analyzing your revision notes.\n"
                     f"• Preserving the *{task.get('tone', 'original')}* tone.\n"
                     f"• Maintaining LinkedIn best practices.\n"
                     f"• Refining the content structure.\n\n"
                     f"The AI is applying your feedback..."
            )
            
            # Generate revised draft
            revised_draft = openai_api.revise_linkedin_post(
                current_draft=task['draft'],
                revision_notes=revision_notes,
                title=task['title'],
                tone=task['tone']
            )
            
            if revised_draft:
                # Update database
                db.update_draft(thread_ts, revised_draft)
                
                # Generate updated hashtag suggestions and engagement score for revised content
                hashtags = openai_api.generate_hashtag_suggestions(revised_draft, task['title'])
                engagement_analysis = openai_api.analyze_engagement_score(revised_draft, task['title'])
                
                # Calculate metrics for comparison
                original_length = len(task['draft'])
                revised_length = len(revised_draft)
                length_change = revised_length - original_length
                
                # Build engagement score text
                engagement_text = ""
                if engagement_analysis:
                    engagement_text = f"• *Engagement Score:* {engagement_analysis['emoji']} {engagement_analysis['score']}/10 ({engagement_analysis['level']})\n"
                
                # Send comprehensive revised draft
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text=f"✨ *Revision Complete!* 🎉\n\n"
                         f"📊 *Changes Made:*\n"
                         f"• *Length:* {length_change:+d} characters ({'expanded' if length_change > 0 else 'condensed' if length_change < 0 else 'similar'}).\n"
                         f"• *Updated based on:* {revision_notes[:100]}{'...' if len(revision_notes) > 100 else ''}\n"
                         f"{engagement_text}"
                         f"\n"
                         f"✅ *Your Revised LinkedIn Post:*"
                )
                
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text=f"```\n{revised_draft}\n```"
                )
                
                # Send engagement feedback if available
                if engagement_analysis and engagement_analysis.get('feedback'):
                    app.client.chat_postMessage(
                        channel=user_id,
                        thread_ts=thread_ts,
                        text=f"📈 *Engagement Analysis:* {engagement_analysis['emoji']}\n\n"
                             f"_{engagement_analysis['feedback']}_"
                    )
                
                # Send updated hashtag suggestions if generated successfully
                if hashtags:
                    app.client.chat_postMessage(
                        channel=user_id,
                        thread_ts=thread_ts,
                        text=f"🏷️ *Updated Hashtag Suggestions:*\n\n"
                             f"`{hashtags}`\n\n"
                             f"💡 *These hashtags have been updated to match your revised content!*"
                    )
                
                # Send next steps
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="🎯 *What's Next?*\n\n"
                         "🔄 *Need more changes?* Share additional feedback and I'll refine it further\n"
                         "✅ *Happy with it?* Type `done` to finalize and close your Linear task\n\n"
                         "🔄 *Navigate back:* `redraft` for new tone | `braindump` to add more ideas\n\n"
                         "💡 *Perfect content takes iteration - keep refining until it's just right!*"
                )
                
                logger.info(f"Successfully revised draft for thread: {thread_ts} (length change: {length_change:+d})")
                
            else:
                logger.error("Groq API failed to generate revision")
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="❌ *Revision Failed!*\n\n"
                         "The AI couldn't process your revision request. This might be due to:\n"
                         "• API rate limits\n"
                         "• Complex revision requirements\n"
                         "• Temporary service issues\n\n"
                         "🔄 **Please try:**\n"
                         "• Simplifying your revision request\n"
                         "• Trying again in a moment\n"
                         "• Typing `/done` if you're satisfied with the current draft"
                )
                
        except Exception as e:
            logger.error(f"Error handling revision: {e}")
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="❌ *Revision Error!*\n\n"
                     "Something went wrong while processing your revision.\n\n"
                     "🔄 *Please try:*\n"
                     "• Submitting your revision request again\n"
                     "• Typing `/done` to finalize the current draft\n"
                     "• Mentioning me for help\n\n"
                     "*Error details have been logged.*"
            )
    
    def handle_phase_navigation(self, user_id: str, thread_ts: str, text: str, task: Dict) -> bool:
        """Handle phase navigation commands. Returns True if navigation command was processed."""
        try:
            text_lower = text.strip().lower()
            
            # Commands to go back to brain dump
            if text_lower in ['back_to_braindump', 'braindump', 'back_to_brain_dump', 'restart_braindump']:
                self.go_back_to_brain_dump(user_id, thread_ts, task)
                return True
            
            # Commands to go back to drafting (only from finalizing)
            if text_lower in ['back_to_drafting', 'redraft', 'back_to_draft'] and task['status'] == 'finalizing':
                self.go_back_to_drafting(user_id, thread_ts, task)
                return True
            
            return False
            
        except Exception as e:
            logger.error(f"Error handling phase navigation: {e}")
            return False
    
    def handle_drafting_input(self, user_id: str, thread_ts: str, text: str):
        """Handle user input during drafting phase (when waiting for tone selection)."""
        try:
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="🎭 *Please select a tone using the buttons above.*\n\n"
                     "If you need to go back and add more to your brain dump, type `braindump`\n\n"
                     "💡 *Available commands:*\n"
                     "• Use tone buttons above\n"
                     "• `braindump` - return to brain dump phase\n"
                     "• `done` - finalize current draft (if available)"
            )
            
        except Exception as e:
            logger.error(f"Error handling drafting input: {e}")
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="❌ *Something went wrong.* Please try using the tone selection buttons above."
            )
    
    def go_back_to_brain_dump(self, user_id: str, thread_ts: str, task: Dict):
        """Transition back to brain dump phase from any other phase."""
        try:
            logger.info(f"Transitioning back to brain dump phase for thread: {thread_ts}")
            
            # Update status to brain dump
            db.update_task_status(thread_ts, 'waiting_dump')
            
            # Stop any existing nudges and restart brain dump nudges
            self.stop_brain_dump_nudges(user_id)
            self.schedule_brain_dump_nudge(user_id, thread_ts)
            
            # Send transition message
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="🔄 *Back to Brain Dump Phase!*\n\n"
                     f"Perfect! You're back in the brain dump phase for: *{task['title']}*\n\n"
                     f"💭 *Continue adding your thoughts and ideas here.*\n"
                     f"Your previous content is preserved, so just keep building on it!\n\n"
                     f"⏰ *When ready to move forward, type:* `drafting`\n\n"
                     f"💡 *Navigation options:*\n"
                     f"• Add more content to your brain dump\n"
                     f"• `drafting` - move to tone selection\n"
                     f"• `done` - finalize current draft (if available)"
            )
            
            logger.info(f"Successfully transitioned back to brain dump for thread: {thread_ts}")
            
        except Exception as e:
            logger.error(f"Error transitioning back to brain dump: {e}")
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="❌ *Error going back to brain dump phase.* Please try again."
            )
    
    def go_back_to_drafting(self, user_id: str, thread_ts: str, task: Dict):
        """Transition back to drafting phase from finalizing phase."""
        try:
            logger.info(f"Transitioning back to drafting phase for thread: {thread_ts}")
            
            # Update status to drafting
            db.update_task_status(thread_ts, 'drafting')
            
            # Send transition message
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="🔄 *Back to Drafting Phase!*\n\n"
                     f"You're back in the drafting phase for: *{task['title']}*\n\n"
                     f"🎭 *Choose a new tone or use the same tone to regenerate your draft.*\n"
                     f"Your brain dump content is preserved.\n\n"
                     f"💡 *Navigation options:*\n"
                     f"• Select a tone using buttons below\n"
                     f"• `braindump` - back to brain dump phase\n"
                     f"• `done` - finalize current draft (if available)"
            )
            
            # Resend tone selection blocks
            tone_blocks = self.create_tone_selection_blocks(thread_ts)
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="🎭 **Choose your tone:**",
                blocks=tone_blocks
            )
            
            logger.info(f"Successfully transitioned back to drafting for thread: {thread_ts}")
            
        except Exception as e:
            logger.error(f"Error transitioning back to drafting: {e}")
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="❌ *Error going back to drafting phase.* Please try again."
            )
    
    def finalize_post(self, user_id: str, thread_ts: str):
        """Finalize the LinkedIn post and close Linear task with comprehensive celebration."""
        try:
            logger.info(f"Finalizing post for thread: {thread_ts}")
            
            # Get task data
            task = db.get_task_by_thread_ts(thread_ts)
            if not task:
                logger.error(f"Task not found for thread: {thread_ts}")
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="❌ *Database Error!* I can't find your task details to finalize. Please mention me for help."
                )
                return
            
            # Validate that we have a draft to finalize
            if not task.get('draft'):
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="⚠️ *No draft found!* Please make sure you've completed the drafting phase first."
                )
                return
            
            # Send finalization progress message
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="🎯 *Finalizing Your LinkedIn Post...* ✨\n\n"
                     "🔄 Saving final draft.\n"
                     "💬 Adding comment to Linear task.\n"
                     "📋 Closing Linear task.\n"
                     "✅ Completing workflow.\n\n"
                     "*Almost there...*"
            )
            
            # Generate hashtags for the comment
            comment_hashtags = openai_api.generate_hashtag_suggestions(task['draft'], task['title'])
            
            # Create comment content with final draft and hashtags
            comment_content = f"✅ **LinkedIn Content Workflow Completed**\n\n**🔥 Final Post:**\n\n{task['draft']}"
            if comment_hashtags:
                comment_content += f"\n\n**#️⃣ Suggested Hashtags:**\n\n{comment_hashtags}"
            comment_content += f"\n\n---\n* 🤖 Automatically generated by Slack LinkedIn Agent*"
            
            # Add comment to Linear task
            comment_success = linear_api.add_comment_to_task(task['linear_task_id'], comment_content)
            if comment_success:
                logger.info(f"Successfully added final post comment to Linear task: {task['linear_task_id']}")
            else:
                logger.warning(f"Failed to add comment to Linear task: {task['linear_task_id']}")
            
            # Close Linear task
            linear_success = linear_api.close_task(task['linear_task_id'])
            
            if linear_success:
                # Update database status
                db.update_task_status(thread_ts, 'done')
                
                # Calculate final metrics and generate engagement score
                draft_length = len(task['draft'])
                word_count = len(task['draft'].split())
                brain_dump_length = len(task.get('brain_dump', ''))
                
                # Generate final hashtags and engagement score for the completed post
                final_hashtags = openai_api.generate_hashtag_suggestions(task['draft'], task['title'])
                final_engagement = openai_api.analyze_engagement_score(task['draft'], task['title'])
                
                # Build engagement score text
                engagement_text = ""
                if final_engagement:
                    engagement_text = f"• *Engagement Score:* {final_engagement['emoji']} {final_engagement['score']}/10 ({final_engagement['level']})\n"
                
                # Send comprehensive celebration message
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="🎉 *CONGRATULATIONS!* 🎉\n\n"
                         "Your LinkedIn content workflow is complete!"
                )
                
                # Send workflow summary
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text=f"📊 *Workflow Summary:*\n"
                         f"• *Task:* {task['title']}\n"
                         f"• *Tone:* {task.get('tone', 'Custom')}\n"
                         f"• *Brain Dump:* {brain_dump_length} characters\n"
                         f"• *Final Draft:* {draft_length} characters, {word_count} words\n"
                         f"{engagement_text}"
                         f"• *Linear Task:* ✅ Closed successfully\n"
                         f"• *Status:* 🎯 Ready for LinkedIn!"
                )
                
                # Send final post with hashtags
                final_post_text = f"🔥 *Your Final LinkedIn Post:*\n\n```\n{task['draft']}\n```"
                if final_hashtags:
                    final_post_text += f"\n\n🏷️ *Hashtags:*\n`{final_hashtags}`"
                
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text=final_post_text
                )
                
                # Send final engagement feedback if available
                if final_engagement and final_engagement.get('feedback'):
                    app.client.chat_postMessage(
                        channel=user_id,
                        thread_ts=thread_ts,
                        text=f"🎯 *Final Engagement Analysis:* {final_engagement['emoji']}\n\n"
                             f"_{final_engagement['feedback']}_\n\n"
                             f"💡 *This analysis can help you understand what makes content engaging on LinkedIn!*"
                    )
                
                # Send next steps and encouragement
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="🚀 *Next Steps:*\n\n"
                         "1. *Copy* the post above\n"
                         "2. *Go to LinkedIn* and create a new post\n"
                         "3. *Paste and publish* your content\n"
                         "4. *Watch the engagement* roll in! 📈\n\n"
                         " "
                         "💡 *Pro tip:* Consider adding relevant hashtags or tagging connections before posting.\n\n"
                         "🎯 *Ready for another post?* Just mention me again to start a new workflow!"
                )
                

                
                logger.info(f"Successfully finalized post for thread: {thread_ts} - Linear task closed")
                
            else:
                logger.warning(f"Linear task closure failed for thread: {thread_ts}")
                
                # Still try to add comment even if closure fails
                comment_hashtags_partial = openai_api.generate_hashtag_suggestions(task['draft'], task['title'])
                comment_content_partial = f"✅ **LinkedIn Content Workflow Completed**\n\n**Final Post:**\n\n{task['draft']}"
                if comment_hashtags_partial:
                    comment_content_partial += f"\n\n**Suggested Hashtags:**\n{comment_hashtags_partial}"
                comment_content_partial += f"\n\n---\n*Automatically generated by Slack LinkedIn Agent*"
                
                comment_success_partial = linear_api.add_comment_to_task(task['linear_task_id'], comment_content_partial)
                if comment_success_partial:
                    logger.info(f"Successfully added final post comment to Linear task (despite closure failure): {task['linear_task_id']}")
                else:
                    logger.warning(f"Failed to add comment to Linear task: {task['linear_task_id']}")
                
                # Update database status anyway
                db.update_task_status(thread_ts, 'done')
                
                # Generate hashtags and engagement score for partial success message too
                partial_hashtags = openai_api.generate_hashtag_suggestions(task['draft'], task['title'])
                partial_engagement = openai_api.analyze_engagement_score(task['draft'], task['title'])
                
                # Build engagement score text for partial success
                partial_engagement_text = ""
                if partial_engagement:
                    partial_engagement_text = f"\n📈 *Engagement Score:* {partial_engagement['emoji']} {partial_engagement['score']}/10 ({partial_engagement['level']})"
                
                partial_post_text = f"📝 **Final Post:**\n```\n{task['draft']}\n```"
                if partial_hashtags:
                    partial_post_text += f"\n\n🏷️ *Hashtags:*\n`{partial_hashtags}`"
                partial_post_text += partial_engagement_text
                
                # Send partial success message
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=thread_ts,
                    text="🎉 **Your LinkedIn Post is Ready!** ✨\n\n"
                         f"{partial_post_text}\n\n"
                         "⚠️ **Note:** I couldn't automatically close the Linear task, but your content is finalized.\n"
                         "Please manually close the Linear task for '{}' when convenient.\n\n"
                         "🚀 **Ready to post on LinkedIn!**".format(task['title'])
                )
                

                
        except Exception as e:
            logger.error(f"Error finalizing post: {e}")
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text="❌ **Finalization Error!**\n\n"
                     "Something went wrong during finalization, but your draft should still be saved.\n\n"
                     "🔄 **Please try:**\n"
                     "• Typing `/done` again\n"
                     "• Mentioning me for help\n"
                     "• Manually closing your Linear task\n\n"
                     "*Your content work isn't lost - I'll help you complete this!*"
            )
    
    def send_error_notification(self, error_message: str):
        """Send error notification to configured channel or admin."""
        try:
            channel = os.getenv('SLACK_CHANNEL_ID')
            if channel:
                app.client.chat_postMessage(
                    channel=channel,
                    text=f"🚨 *Slack Agent Error*\n```{error_message}```"
                )
        except Exception as e:
            logger.error(f"Error sending error notification: {e}")
    
    def send_daily_task_prompt_to_user(self, user_id: str):
        """Send daily task prompt to a specific user using unified function."""
        try:
            logger.info(f"Sending daily task prompt to user {user_id}")
            self.send_task_selection_prompt(user_id, is_daily_prompt=True)
        except Exception as e:
            logger.error(f"Error sending daily task prompt to user {user_id}: {e}")
    
    def schedule_nudge_reminder(self, user_id: str):
        """Schedule a nudge reminder with exponential backoff."""
        try:
            if user_id not in user_daily_nudges:
                return
            
            nudge_data = user_daily_nudges[user_id]
            
            # Check if we've reached max nudges for the day
            if nudge_data['count'] >= MAX_DAILY_NUDGES:
                logger.info(f"Max daily nudges reached for user {user_id}")
                return
            
            # Calculate next nudge time using exponential backoff
            wait_minutes = nudge_data['next_wait']
            nudge_time = datetime.now(TIMEZONE) + timedelta(minutes=wait_minutes)
            
            # Schedule the nudge
            job_id = f"nudge_{user_id}_{int(time.time())}"
            scheduler.add_job(
                func=self.send_nudge_reminder,
                trigger='date',
                run_date=nudge_time,
                args=[user_id],
                id=job_id
            )
            
            # Update nudge tracking
            nudge_data['count'] += 1
            nudge_data['next_wait'] = wait_minutes * 2  # Double for next time (exponential backoff)
            
            logger.info(f"Scheduled nudge #{nudge_data['count']} for user {user_id} in {wait_minutes} minutes")
            
        except Exception as e:
            logger.error(f"Error scheduling nudge reminder for user {user_id}: {e}")
    
    def send_nudge_reminder(self, user_id: str):
        """Send a nudge reminder to user."""
        try:
            if user_id not in user_daily_nudges:
                return
            
            nudge_data = user_daily_nudges[user_id]
            nudge_count = nudge_data['count']
            
            # Different messages based on nudge count
            if nudge_count == 1:
                message = (
                    f"👋 *Quick nudge!*\n\n"
                    f"Your Linear tasks are still waiting for some LinkedIn magic. "
                    f"Just takes a few minutes to get started!\n\n"
                    f"Ready to pick a task?"
                )
            elif nudge_count == 2:
                message = (
                    f"🔔 *Second reminder*\n\n"
                    f"Don't let those great content ideas slip away! "
                    f"Your audience is waiting for your insights.\n\n"
                    f"Which task speaks to you today?"
                )
            else:  # Final nudge
                message = (
                    f"⏰ *Final reminder for today*\n\n"
                    f"This is my last nudge for today. Your LinkedIn presence is important - "
                    f"even 10 minutes can create something impactful!\n\n"
                    f"I'll be here whenever you're ready. 🚀"
                )
            
            app.client.chat_postMessage(
                channel=user_id,
                text=message
            )
            
            # If not the final nudge, schedule the next one
            if nudge_count < MAX_DAILY_NUDGES:
                self.schedule_nudge_reminder(user_id)
            
            logger.info(f"Sent nudge #{nudge_count} to user {user_id}")
            
        except Exception as e:
            logger.error(f"Error sending nudge reminder to user {user_id}: {e}")
    
    def mark_user_active(self, user_id: str):
        """Mark user as active and stop nudges for the day."""
        try:
            if user_id in user_daily_nudges:
                # Cancel any pending nudge jobs
                job_id_pattern = f"nudge_{user_id}_"
                for job in scheduler.get_jobs():
                    if job.id.startswith(job_id_pattern):
                        scheduler.remove_job(job.id)
                        logger.info(f"Cancelled pending nudge job: {job.id}")
                
                # Remove from daily nudges tracking
                del user_daily_nudges[user_id]
                logger.info(f"User {user_id} marked as active - stopped nudges for today")
            
            # Also stop brain dump nudges when user becomes active
            self.stop_brain_dump_nudges(user_id)
                
        except Exception as e:
            logger.error(f"Error marking user {user_id} as active: {e}")
    
    def schedule_brain_dump_nudge(self, user_id: str, thread_ts: str):
        """Schedule a brain dump nudge reminder with exponential backoff."""
        try:
            if user_id not in user_brain_dump_nudges:
                user_brain_dump_nudges[user_id] = {
                    'count': 0,
                    'last_nudge': datetime.now(TIMEZONE),
                    'next_wait': 5,  # Start with 5 minutes
                    'thread_ts': thread_ts
                }
            
            nudge_data = user_brain_dump_nudges[user_id]
            
            # Check if we've reached max nudges
            if nudge_data['count'] >= MAX_DAILY_NUDGES:
                logger.info(f"Max brain dump nudges reached for user {user_id}")
                return
            
            # Calculate next nudge time using exponential backoff
            wait_minutes = nudge_data['next_wait']
            nudge_time = datetime.now(TIMEZONE) + timedelta(minutes=wait_minutes)
            
            # Schedule the nudge
            job_id = f"brain_dump_nudge_{user_id}_{int(time.time())}"
            scheduler.add_job(
                func=self.send_brain_dump_nudge,
                trigger='date',
                run_date=nudge_time,
                args=[user_id],
                id=job_id
            )
            
            # Update nudge tracking
            nudge_data['count'] += 1
            nudge_data['next_wait'] = wait_minutes * 2  # Double for next time (exponential backoff)
            
            logger.info(f"Scheduled brain dump nudge #{nudge_data['count']} for user {user_id} in {wait_minutes} minutes")
            
        except Exception as e:
            logger.error(f"Error scheduling brain dump nudge for user {user_id}: {e}")
    
    def send_brain_dump_nudge(self, user_id: str):
        """Send a brain dump nudge reminder to user."""
        try:
            if user_id not in user_brain_dump_nudges:
                return
            
            nudge_data = user_brain_dump_nudges[user_id]
            nudge_count = nudge_data['count']
            thread_ts = nudge_data['thread_ts']
            
            # Different messages based on nudge count
            if nudge_count == 1:
                message = (
                    f"🧠 *Brain dump reminder!*\n\n"
                    f"Don't forget to continue adding thoughts to your brain dump. "
                    f"The more ideas you share, the better your LinkedIn post will be!\n\n"
                    f"Type `drafting` when ready to move to the next step."
                )
            elif nudge_count == 2:
                message = (
                    f"💭 *Still thinking?*\n\n"
                    f"Keep adding your thoughts and ideas to the brain dump. "
                    f"Even random thoughts can become great content!\n\n"
                    f"Ready to draft? Just type `drafting`"
                )
            else:  # Final nudge
                message = (
                    f"⏰ *Final brain dump reminder*\n\n"
                    f"This is my last reminder about your brain dump. "
                    f"When you're ready, type `drafting` to create your LinkedIn post.\n\n"
                    f"I'll be here when you return! 🚀"
                )
            
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=thread_ts,
                text=message
            )
            
            # If not the final nudge, schedule the next one
            if nudge_count < MAX_DAILY_NUDGES:
                self.schedule_brain_dump_nudge(user_id, thread_ts)
            
            logger.info(f"Sent brain dump nudge #{nudge_count} to user {user_id}")
            
        except Exception as e:
            logger.error(f"Error sending brain dump nudge to user {user_id}: {e}")
    
    def stop_brain_dump_nudges(self, user_id: str):
        """Stop brain dump nudges for a user."""
        try:
            if user_id in user_brain_dump_nudges:
                # Cancel any pending brain dump nudge jobs
                job_id_pattern = f"brain_dump_nudge_{user_id}_"
                for job in scheduler.get_jobs():
                    if job.id.startswith(job_id_pattern):
                        scheduler.remove_job(job.id)
                        logger.info(f"Cancelled pending brain dump nudge job: {job.id}")
                
                # Remove from brain dump nudges tracking
                del user_brain_dump_nudges[user_id]
                logger.info(f"Stopped brain dump nudges for user {user_id}")
                
        except Exception as e:
            logger.error(f"Error stopping brain dump nudges for user {user_id}: {e}")
    
    def send_daily_prompts_to_all_users(self):
        """Send daily task prompts to all configured users."""
        try:
            # For now, we'll send to a configured list of users
            # In production, this could be fetched from a database of active users
            configured_users = os.getenv('DAILY_PROMPT_USERS', '').split(',')
            configured_users = [user.strip() for user in configured_users if user.strip()]
            
            if not configured_users:
                logger.info("No users configured for daily prompts")
                return
            
            logger.info(f"Sending daily prompts to {len(configured_users)} users")
            
            for user_id in configured_users:
                try:
                    self.send_daily_task_prompt_to_user(user_id)
                except Exception as e:
                    logger.error(f"Failed to send daily prompt to user {user_id}: {e}")
                    
        except Exception as e:
            logger.error(f"Error in send_daily_prompts_to_all_users: {e}")

# Initialize workflow manager
workflow = SlackAgentWorkflow()

# Event handlers
@app.action(re.compile(r"select_task_.*"))
def handle_task_selection(ack, body, action):
    """Handle task selection and initiate brain dump phase."""
    ack()
    try:
        user_id = body['user']['id']
        task_id = action['value']
        
        # Get the original message timestamp to reply in thread
        original_message_ts = body.get('message', {}).get('ts')
        
        logger.info(f"User {user_id} selected task {task_id}")
        
        # Mark user as active to stop daily nudges
        workflow.mark_user_active(user_id)
        
        # Send immediate feedback to user - IN THREAD
        app.client.chat_postMessage(
            channel=user_id,
            thread_ts=original_message_ts,
            text=f"🔥 *Great choice!* Fetching task details and setting up your workflow..."
        )
        
        # Get task details from Linear
        task_details = linear_api.get_task_details(task_id)
        if task_details:
            logger.info(f"Successfully fetched task details: {task_details['title']}")
            
            # Start brain dump phase
            thread_ts = workflow.start_brain_dump_phase(user_id, task_id, task_details['title'])
            if thread_ts:
                # Send success confirmation - IN THREAD
                app.client.chat_postMessage(
                    channel=user_id,
                    thread_ts=original_message_ts,
                    text=f"✅ *Workflow started!* Check the brain dump thread above to begin."
                )
                
                logger.info(f"Successfully started brain dump for user {user_id}, task: {task_details['title']}")
            else:
                raise Exception("Failed to start brain dump phase")
                
        else:
            logger.error(f"Failed to fetch task details for task_id: {task_id}")
            app.client.chat_postMessage(
                channel=user_id,
                thread_ts=original_message_ts,
                text="❌ *Oops!* I couldn't fetch the task details. This might be a temporary issue.\n\n"
                     "Please try selecting the task again, or check your Linear integration."
            )
            
    except Exception as e:
        logger.error(f"Error handling task selection: {e}")
        app.client.chat_postMessage(
            channel=user_id,
            thread_ts=original_message_ts,
            text="❌ *Something went wrong!* Please try selecting a task again.\n\n"
                 "If this continues, send me 'help' for assistance."
        )

@app.action("create_new_post")
def handle_create_new_post(ack, body):
    """Handle create new post request."""
    ack()
    try:
        user_id = body['user']['id']
        
        # Mark user as active to stop daily nudges
        workflow.mark_user_active(user_id)
        
        # Track that user is creating new task
        workflow.active_new_task_requests[user_id] = time.time()
        
        # Send enhanced guidance
        app.client.chat_postMessage(
            channel=user_id,
            text="🚀 *Create New LinkedIn Post*\n\n"
                 "I'll create a new Linear task for your content idea and guide you through the workflow.\n\n"
                 "📝 *Please provide a clear, descriptive title for your new post idea:*\n\n"
                 "*Examples:*\n"
                 "• _\"5 lessons from my startup failure\"_\n"
                 "• _\"Why remote work is changing tech culture\"_\n"
                 "• _\"Data visualization best practices for PMs\"_\n\n"
                 " "
                 "🎯 *What's your LinkedIn post idea about?*"
        )
        
        logger.info(f"User {user_id} initiated new post creation")
        
    except Exception as e:
        logger.error(f"Error handling create new post: {e}")
        try:
            app.client.chat_postMessage(
                channel=user_id,
                text="❌ *Something went wrong* starting the new post creation. Please try again or send me 'help' for assistance."
            )
        except:
            pass

@app.action(re.compile(r"select_tone_.*"))
def handle_tone_selection(ack, body, action):
    """Handle tone selection with enhanced feedback."""
    ack()
    try:
        user_id = body['user']['id']
        thread_ts, tone = action['value'].split('|')
        
        logger.info(f"User {user_id} selected tone '{tone}' for thread {thread_ts}")
        
        # Send immediate confirmation
        app.client.chat_postMessage(
            channel=user_id,
            thread_ts=thread_ts,
            text=f"🎭 *Excellent choice!* You've selected the *{tone}* tone.\n\n"
                 f"🤖 The AI is now crafting your LinkedIn post using:\n\n"
                 f"• Your brain dump content.\n"
                 f"• *{tone}* tone and style.\n"
                 f"• LinkedIn best practices.\n\n"
                 f" "
                 f"⏳ This should take just a moment..."
                 f" "
        )
        
        # Generate draft with selected tone
        workflow.generate_draft(user_id, thread_ts, tone)
        
    except ValueError as e:
        logger.error(f"Error parsing tone selection: {e}")
        app.client.chat_postMessage(
            channel=user_id,
            text="❌ *Something went wrong* with your tone selection. Please try selecting a tone again."
        )
    except Exception as e:
        logger.error(f"Error handling tone selection: {e}")
        app.client.chat_postMessage(
            channel=user_id,
            text="❌ *Unexpected error* during tone selection. Please try again or mention me for help."
        )

@app.event("message")
def handle_message(event, say):
    """Handle direct messages and threaded messages."""
    try:
        # Safely get user_id and validate it exists
        user_id = event.get('user')
        if not user_id:
            logger.debug("Message event missing user field, skipping")
            return
            
        text = event.get('text', '')
        thread_ts = event.get('thread_ts')
        channel_type = event.get('channel_type', '')
        
        # Skip bot messages
        if event.get('bot_id'):
            return
        
        # Only handle direct messages (im) - ignore all channel messages
        if channel_type != 'im':
            return
        
        # Log message type for debugging
        logger.info(f"Received DM from user {user_id}: {text[:100]}...")
        
        # Mark user as active to stop daily nudges (for meaningful interactions)
        workflow.mark_user_active(user_id)
        
        # Handle direct messages without threads - show task selection
        if not thread_ts and not user_id in workflow.active_new_task_requests:
            # Check if it's a command
            if text.strip().lower() in ['help', '/help']:
                say(
                    text="🤖 *Slack LinkedIn Agent Help*\n\n"
                         "I help you create LinkedIn posts through this workflow:\n"
                         "1. 💬 Message me to see Linear tasks\n"
                         "2. 🧠 Brain dump phase - share your ideas\n"
                         "3. 🎨 Choose tone and generate draft\n"
                         "4. ✏️ Revise as needed\n"
                         "5. 🎉 Finalize and close Linear task\n\n"
                         "**Forward Commands:**\n"
                         "• Send any message - show Linear tasks\n"
                         "• `drafting` - finish brain dump\n"
                         "• `done` - finalize post\n\n"
                         "**Navigation Commands:**\n"
                         "• `braindump` - go back to brain dump phase\n"
                         "• `redraft` - go back to tone selection\n"
                         "• `help` - show this help\n\n"
                         "🔄 *You can now move back and forth between phases!*"
                )
                return
            else:
                # Send task selection prompt for any other DM (not a daily prompt)
                workflow.send_task_selection_prompt(user_id, is_daily_prompt=False)
                return
        
        # Handle finalization command
        if text.strip().lower() in ['/done', 'done', '\\done']:
            if thread_ts:
                workflow.finalize_post(user_id, thread_ts)
            else:
                say("ℹ️ Use `done` within a thread to finalize a post.")
            return
        
        # Handle new task creation
        if user_id in workflow.active_new_task_requests:
            # Check if request has timed out (10 minutes)
            request_time = workflow.active_new_task_requests[user_id]
            if time.time() - request_time > 600:  # 10 minutes timeout
                del workflow.active_new_task_requests[user_id]
                say("⏰ *New post creation timed out.*\n\n"
                    "Please send me a message again to start a new workflow.")
                return
                
            title = text.strip()
            
            # Validate title
            if len(title) < 3:
                say("⚠️ *Please provide a more descriptive title* (at least 3 characters).\n\n"
                    "What's the title of your new LinkedIn post idea?")
                return
            
            # Send feedback to user
            say(f"🔄 *Creating Linear task: '{title}'*\n\n"
                "Please wait while I set up your new workflow...")
            
            # Create new Linear task
            task_id = linear_api.create_new_task(title)
            if task_id:
                logger.info(f"Successfully created Linear task {task_id} for user {user_id}: {title}")
                
                # Send success confirmation
                say(f"✅ *Linear task created successfully!*\n\n"
                    f"*Task:* {title}\n"
                    f"*ID:* {task_id}\n\n"
                    f"🧠 Starting brain dump phase...")
                
                # Start brain dump phase
                thread_ts = workflow.start_brain_dump_phase(user_id, task_id, title)
                if thread_ts:
                    del workflow.active_new_task_requests[user_id]
                    logger.info(f"Successfully started brain dump phase for new task {task_id}")
                    
                    # Additional confirmation for new task workflow
                    say(f"🎉 *Perfect! Your workflow is ready.*\n\n"
                        f"📋 *Linear Task Created:* {title}\n"
                        f"🧠 *Brain Dump Phase Started*\n\n"
                        f"Check the thread above to start sharing your thoughts and ideas!")
                else:
                    logger.error(f"Failed to start brain dump phase for task {task_id}")
                    say("❌ *Error starting brain dump phase.* The Linear task was created but something went wrong.\n\n"
                        f"*Task ID:* {task_id}\n"
                        f"*Title:* {title}\n\n"
                        f"Please send me a message again to retry the workflow.")
            else:
                logger.error(f"Failed to create Linear task for user {user_id}: {title}")
                say("❌ *Sorry, I couldn't create the Linear task.*\n\n"
                    "This might be due to:\n"
                    "• Linear API connectivity issues\n"
                    "• Insufficient permissions\n"
                    "• Invalid title format\n\n"
                    "🔄 *Please try again with a different title, or send me 'help' for assistance.*")
                # Keep user in active_new_task_requests so they can try again
            return
        
        # Handle threaded messages (brain dump, drafting, or revisions)
        if thread_ts:
            task = db.get_task_by_thread_ts(thread_ts)
            if task:
                logger.info(f"Found task for thread {thread_ts}: status={task['status']}, title={task['title']}")
                
                # Handle phase navigation commands first
                if workflow.handle_phase_navigation(user_id, thread_ts, text, task):
                    return
                
                # Handle phase-specific content
                if task['status'] == 'waiting_dump':
                    logger.info(f"Processing brain dump input: {text[:50]}...")
                    workflow.handle_brain_dump_input(user_id, thread_ts, text)
                elif task['status'] == 'drafting':
                    logger.info(f"Processing drafting phase input: {text[:50]}...")
                    workflow.handle_drafting_input(user_id, thread_ts, text)
                elif task['status'] == 'finalizing':
                    logger.info(f"Processing revision request: {text[:50]}...")
                    workflow.handle_revision_request(user_id, thread_ts, text)
                else:
                    logger.warning(f"Unexpected task status: {task['status']}")
            else:
                logger.warning(f"No task found for thread_ts: {thread_ts}")
                say("ℹ️ I couldn't find an active task for this thread. Try starting a new workflow.")
        
    except Exception as e:
        logger.error(f"Error handling message: {e}")
        try:
            say("❌ Sorry, I encountered an error processing your message. Please try again.")
        except:
            pass

def main():
    """Main function to start the Slack agent."""
    try:
        # Initialize database
        db.init_database()
        logger.info("Database initialized")
        
        # Test API connections
        if not linear_api.test_linear_connection():
            logger.error("Linear API connection failed")
            return
        
        if not openai_api.test_groq_connection():
            logger.error("Groq API connection failed")
            return
        
        # Set up daily scheduler for task prompts
        scheduler.add_job(
            func=workflow.send_daily_prompts_to_all_users,
            trigger=CronTrigger(hour=DAILY_PROMPT_HOUR, minute=DAILY_PROMPT_MINUTES, timezone=TIMEZONE),
            id='daily_task_prompts',
            name='Daily LinkedIn Task Prompts'
        )
        logger.info(f"Daily scheduler set up for {DAILY_PROMPT_HOUR}:{DAILY_PROMPT_MINUTES:02d} {TIMEZONE}")
        
        # Start the Slack app
        logger.info("Starting Slack Agent...")
        handler = SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"])
        handler.start()
        
    except Exception as e:
        logger.error(f"Error starting Slack agent: {e}")
        workflow.send_error_notification(f"Failed to start Slack agent: {str(e)}")

if __name__ == "__main__":
    main()