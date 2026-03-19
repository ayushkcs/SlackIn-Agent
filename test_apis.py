"""
API Connection Test Script for Slack Agent
Helps debug Linear and Groq API connection issues.
"""

import os
import sys
import logging
from dotenv import load_dotenv

# Setup logging for this test
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def test_environment_variables():
    """Test if all required environment variables are set."""
    print("🔍 Checking Environment Variables...")
    
    load_dotenv()
    
    required_vars = {
        'GROQ_API_KEY': os.getenv('GROQ_API_KEY'),
        'LINEAR_API_KEY': os.getenv('LINEAR_API_KEY'),
        'SLACK_BOT_TOKEN': os.getenv('SLACK_BOT_TOKEN'),
        'SLACK_APP_TOKEN': os.getenv('SLACK_APP_TOKEN'),
        'SLACK_SIGNING_SECRET': os.getenv('SLACK_SIGNING_SECRET')
    }
    
    all_good = True
    
    for var_name, var_value in required_vars.items():
        # SLACK_SIGNING_SECRET is optional for development
        if var_name == 'SLACK_SIGNING_SECRET' and not var_value:
            print(f"⚠️ {var_name} is not set (optional for development, required for production)")
            continue
            
        if not var_value:
            print(f"❌ {var_name} is not set")
            all_good = False
        elif var_value.startswith('your-') and var_value.endswith('-here'):
            print(f"⚠️ {var_name} is still set to placeholder value: {var_value}")
            all_good = False
        else:
            # Show only first and last few characters for security
            masked_value = var_value[:8] + "..." + var_value[-4:] if len(var_value) > 12 else "***"
            print(f"✅ {var_name} is set: {masked_value}")
    
    return all_good

def test_linear_api_detailed():
    """Test Linear API with detailed error reporting."""
    print("\n🔗 Testing Linear API Connection...")
    
    try:
        import linear_api
        
        # Test basic connection
        print("📋 Testing Linear API authentication...")
        result = linear_api.test_linear_connection()
        
        if result:
            print("✅ Linear API connection successful!")
            
            # Test fetching tasks
            print("📋 Testing task fetching...")
            tasks = linear_api.fetch_assigned_tasks(5)
            print(f"✅ Found {len(tasks)} tasks")
            for task in tasks:
                print(f"   - {task['title']} ({task['id']})")
        else:
            print("❌ Linear API connection failed")
            
    except Exception as e:
        print(f"❌ Linear API test failed with exception: {e}")
        print("\n🔧 Check your LINEAR_API_KEY in the .env file")

def test_groq_api_detailed():
    """Test Groq API with detailed error reporting."""
    print("\n🤖 Testing Groq API Connection...")
    
    try:
        import openai_api
        
        print("📋 Testing Groq API authentication...")
        result = openai_api.test_groq_connection()
        
        if result:
            print("✅ Groq API connection successful!")
            
            # Test draft generation
            print("📋 Testing draft generation...")
            test_draft = openai_api.generate_linkedin_post_draft(
                title="Test Post",
                brain_dump="This is a test brain dump with some ideas about AI and automation.",
                tone="Professional"
            )
            
            if test_draft:
                print("✅ Draft generation successful!")
                print(f"   Preview: {test_draft[:100]}...")
            else:
                print("⚠️ Draft generation failed")
        else:
            print("❌ Groq API connection failed")
            
    except Exception as e:
        print(f"❌ Groq API test failed with exception: {e}")
        print("\n🔧 Check your GROQ_API_KEY in the .env file")

def test_database():
    """Test database initialization."""
    print("\n💾 Testing Database...")
    
    try:
        import db
        db.init_database()
        print("✅ Database initialization successful!")
        
        # Test creating a sample task
        test_thread_ts = "test_" + str(int(os.urandom(4).hex(), 16))
        success = db.create_task(test_thread_ts, "test_linear_id", "Test Task")
        if success:
            print("✅ Database write test successful!")
            # Clean up
            db.delete_task(test_thread_ts)
            print("✅ Database cleanup successful!")
        else:
            print("⚠️ Database write test failed")
            
    except Exception as e:
        print(f"❌ Database test failed: {e}")

def test_slack_api_detailed():
    """Test Slack API with detailed error reporting."""
    print("\n💬 Testing Slack API Connection...")
    
    try:
        from slack_bolt import App
        from slack_sdk.errors import SlackApiError
        
        # Get tokens from environment
        slack_bot_token = os.getenv('SLACK_BOT_TOKEN')
        slack_app_token = os.getenv('SLACK_APP_TOKEN')
        slack_signing_secret = os.getenv('SLACK_SIGNING_SECRET')
        
        # Validate tokens are set
        if not slack_bot_token:
            print("❌ SLACK_BOT_TOKEN is not set")
            return False
        
        if not slack_app_token:
            print("❌ SLACK_APP_TOKEN is not set")
            return False
        
        if not slack_signing_secret:
            print("⚠️ SLACK_SIGNING_SECRET is not set (required for production)")
        
        # Check for placeholder values
        if slack_bot_token.startswith('xoxb-your-'):
            print("⚠️ SLACK_BOT_TOKEN is still set to placeholder value")
            return False
        
        if slack_app_token.startswith('xapp-your-'):
            print("⚠️ SLACK_APP_TOKEN is still set to placeholder value")
            return False
        
        print("📋 Testing Slack Bot Token authentication...")
        
        # Initialize Slack app
        app = App(token=slack_bot_token)
        
        # Test basic API call - get bot info
        try:
            response = app.client.auth_test()
            if response["ok"]:
                bot_user_id = response.get("user_id")
                bot_name = response.get("user")
                team_name = response.get("team")
                print(f"✅ Slack Bot Token authentication successful!")
                print(f"   Bot User: {bot_name} ({bot_user_id})")
                print(f"   Team: {team_name}")
            else:
                print(f"❌ Slack Bot Token authentication failed: {response.get('error', 'Unknown error')}")
                return False
                
        except SlackApiError as e:
            print(f"❌ Slack API error: {e.response['error']}")
            if e.response['error'] == 'invalid_auth':
                print("   This usually means your SLACK_BOT_TOKEN is invalid")
            elif e.response['error'] == 'token_revoked':
                print("   Your token has been revoked. Generate a new one.")
            elif e.response['error'] == 'account_inactive':
                print("   Your Slack account is inactive")
            return False
        
        # Test Socket Mode token if available
        if slack_app_token:
            print("📋 Testing Socket Mode App Token...")
            try:
                # We can't easily test socket mode without starting a full connection,
                # but we can validate the token format
                if slack_app_token.startswith('xapp-'):
                    print("✅ Socket Mode App Token format looks correct")
                else:
                    print("⚠️ Socket Mode App Token doesn't start with 'xapp-'")
            except Exception as e:
                print(f"⚠️ Socket Mode token validation failed: {e}")
        
        # Test if bot can send messages (requires proper permissions)
        print("📋 Testing bot permissions...")
        try:
            # Try to get conversations list (requires channels:read scope)
            conversations = app.client.conversations_list(limit=1, types="public_channel")
            if conversations["ok"]:
                print("✅ Bot has proper channel read permissions")
            else:
                print("⚠️ Bot may not have required channel permissions")
        except SlackApiError as e:
            print(f"⚠️ Permission test failed: {e.response['error']}")
            if e.response['error'] == 'missing_scope':
                print("   Bot is missing required OAuth scopes")
        
        print("✅ Slack API connection test completed successfully!")
        return True
        
    except ImportError as e:
        print(f"❌ Failed to import Slack SDK: {e}")
        print("   Run: pip install slack-bolt")
        return False
    except Exception as e:
        print(f"❌ Slack API test failed with exception: {e}")
        return False

def main():
    """Main test function."""
    print("🧪 Slack LinkedIn Agent API Test Suite")
    print("=" * 50)
    
    # Test environment variables first
    env_ok = test_environment_variables()
    
    if not env_ok:
        print("\n❌ Environment variable issues found. Please fix these first.")
        print("📝 Copy env_template.txt to .env and fill in your actual API keys.")
        return False
    
    # Test database
    test_database()
    
    # Test APIs
    test_slack_api_detailed()
    test_linear_api_detailed()
    test_groq_api_detailed()
    
    print("\n🎉 API testing completed!")
    return True

if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1) 