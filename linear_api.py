import requests
import logging
from typing import List, Dict, Optional
import os
from dotenv import load_dotenv

load_dotenv()

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

LINEAR_API_KEY = os.getenv('LINEAR_API_KEY')
LINEAR_API_URL = 'https://api.linear.app/graphql'

def get_headers() -> Dict[str, str]:
    """Get headers for Linear API requests."""
    if not LINEAR_API_KEY:
        logger.error("LINEAR_API_KEY environment variable is not set")
        raise ValueError("LINEAR_API_KEY environment variable is not set")
    
    if LINEAR_API_KEY == 'your-linear-api-key-here':
        logger.error("LINEAR_API_KEY is still set to placeholder value")
        raise ValueError("Please update LINEAR_API_KEY in .env file with your actual API key")
    
    return {
        'Authorization': LINEAR_API_KEY,
        'Content-Type': 'application/json'
    }

def fetch_assigned_tasks(limit: int = 5) -> List[Dict[str, str]]:
    """
    Fetch the top assigned tasks from Linear.
    Returns a list of dictionaries with 'id' and 'title' keys.
    """
    try:
        query = """
        {
          viewer {
            assignedIssues(first: %d, orderBy: updatedAt, filter: { state: { type: { neq: "completed" } } }) {
              nodes {
                id
                title
                identifier
                description
                priority
                createdAt
              }
            }
          }
        }
        """ % limit
        
        response = requests.post(
            LINEAR_API_URL,
            json={'query': query},
            headers=get_headers(),
            timeout=30
        )
        
        if response.status_code != 200:
            logger.error(f"Linear API request failed with status {response.status_code}: {response.text}")
            return []
        
        data = response.json()
        
        if 'errors' in data:
            logger.error(f"Linear API returned errors: {data['errors']}")
            return []
        
        tasks = []
        issues = data.get('data', {}).get('viewer', {}).get('assignedIssues', {}).get('nodes', [])
        
        for issue in issues:
            tasks.append({
                'id': issue['id'],
                'title': issue['title'],
                'identifier': issue.get('identifier', ''),
                'description': issue.get('description', ''),
                'priority': issue.get('priority', 0),
                'created_at': issue.get('createdAt', '')
            })
        
        logger.info(f"Successfully fetched {len(tasks)} tasks from Linear")
        return tasks
        
    except Exception as e:
        logger.error(f"Error fetching tasks from Linear: {e}")
        return []

def create_new_task(title: str, description: str = '') -> Optional[str]:
    """
    Create a new task in Linear.
    Returns the task ID if successful, None otherwise.
    """
    try:
        logger.info(f"Creating new Linear task with title: '{title}'")
        
        # First, get the team ID and state ID for new tasks
        team_info = get_team_info()
        if not team_info:
            logger.error("Could not get team information for creating task")
            return None
        
        team_id = team_info['team_id']
        logger.info(f"Using team ID: {team_id} for new task creation")
        
        mutation = """
        mutation IssueCreate($input: IssueCreateInput!) {
          issueCreate(input: $input) {
            success
            issue {
              id
              title
              identifier
            }
          }
        }
        """
        
        variables = {
            'input': {
                'title': title,
                'description': description,
                'teamId': team_id
            }
        }
        
        response = requests.post(
            LINEAR_API_URL,
            json={
                'query': mutation,
                'variables': variables
            },
            headers=get_headers(),
            timeout=30
        )
        
        if response.status_code != 200:
            logger.error(f"Linear API request failed with status {response.status_code}: {response.text}")
            return None
        
        data = response.json()
        
        if 'errors' in data:
            logger.error(f"Linear API returned errors when creating task '{title}': {data['errors']}")
            return None
        
        result = data.get('data', {}).get('issueCreate', {})
        
        if result.get('success'):
            issue_id = result.get('issue', {}).get('id')
            identifier = result.get('issue', {}).get('identifier')
            logger.info(f"Successfully created Linear task: '{title}' (ID: {issue_id}, Identifier: {identifier})")
            return issue_id
        else:
            logger.error(f"Failed to create Linear task '{title}' - success flag was False")
            logger.error(f"Full response: {result}")
            return None
            
    except Exception as e:
        logger.error(f"Error creating task in Linear: {e}")
        return None

def close_task(task_id: str) -> bool:
    """
    Close a task in Linear by updating its state to completed.
    Returns True if successful, False otherwise.
    """
    try:
        # First, get the completed state ID
        completed_state_id = get_completed_state_id()
        if not completed_state_id:
            logger.error("Could not get completed state ID for closing task")
            return False
        
        mutation = """
        mutation IssueUpdate($id: String!, $input: IssueUpdateInput!) {
          issueUpdate(id: $id, input: $input) {
            success
            issue {
              id
              title
              state {
                name
              }
            }
          }
        }
        """
        
        variables = {
            'id': task_id,
            'input': {
                'stateId': completed_state_id
            }
        }
        
        response = requests.post(
            LINEAR_API_URL,
            json={
                'query': mutation,
                'variables': variables
            },
            headers=get_headers(),
            timeout=30
        )
        
        if response.status_code != 200:
            logger.error(f"Linear API request failed with status {response.status_code}: {response.text}")
            return False
        
        data = response.json()
        
        if 'errors' in data:
            logger.error(f"Linear API returned errors: {data['errors']}")
            return False
        
        result = data.get('data', {}).get('issueUpdate', {})
        
        if result.get('success'):
            logger.info(f"Successfully closed Linear task: {task_id}")
            return True
        else:
            logger.error(f"Failed to close Linear task: {task_id}")
            return False
            
    except Exception as e:
        logger.error(f"Error closing task in Linear: {e}")
        return False

def get_team_info() -> Optional[Dict]:
    """
    Get team information needed for creating tasks.
    Returns team ID if successful, None otherwise.
    """
    try:
        query = """
        {
          viewer {
            teams(first: 1) {
              nodes {
                id
                name
              }
            }
          }
        }
        """
        
        response = requests.post(
            LINEAR_API_URL,
            json={'query': query},
            headers=get_headers(),
            timeout=30
        )
        
        if response.status_code != 200:
            logger.error(f"Linear API request failed with status {response.status_code}: {response.text}")
            return None
        
        data = response.json()
        
        if 'errors' in data:
            logger.error(f"Linear API returned errors: {data['errors']}")
            return None
        
        teams = data.get('data', {}).get('viewer', {}).get('teams', {}).get('nodes', [])
        
        if teams:
            team = teams[0]
            return {
                'team_id': team['id'],
                'team_name': team['name']
            }
        
        logger.error("No teams found for user")
        return None
        
    except Exception as e:
        logger.error(f"Error getting team info from Linear: {e}")
        return None

def get_completed_state_id() -> Optional[str]:
    """
    Get the completed state ID for closing tasks.
    Returns state ID if successful, None otherwise.
    """
    try:
        query = """
        {
          workflowStates(filter: { type: { eq: "completed" } }, first: 1) {
            nodes {
              id
              name
              type
            }
          }
        }
        """
        
        response = requests.post(
            LINEAR_API_URL,
            json={'query': query},
            headers=get_headers(),
            timeout=30
        )
        
        if response.status_code != 200:
            logger.error(f"Linear API request failed with status {response.status_code}: {response.text}")
            return None
        
        data = response.json()
        
        if 'errors' in data:
            logger.error(f"Linear API returned errors: {data['errors']}")
            return None
        
        states = data.get('data', {}).get('workflowStates', {}).get('nodes', [])
        
        if states:
            return states[0]['id']
        
        logger.error("No completed state found")
        return None
        
    except Exception as e:
        logger.error(f"Error getting completed state ID from Linear: {e}")
        return None

def get_task_details(task_id: str) -> Optional[Dict]:
    """
    Get detailed information about a specific task.
    Returns task details if successful, None otherwise.
    """
    try:
        query = """
        query GetIssue($id: String!) {
          issue(id: $id) {
            id
            title
            description
            identifier
            priority
            createdAt
            updatedAt
            state {
              name
              type
            }
          }
        }
        """
        
        variables = {'id': task_id}
        
        response = requests.post(
            LINEAR_API_URL,
            json={
                'query': query,
                'variables': variables
            },
            headers=get_headers(),
            timeout=30
        )
        
        if response.status_code != 200:
            logger.error(f"Linear API request failed with status {response.status_code}: {response.text}")
            return None
        
        data = response.json()
        
        if 'errors' in data:
            logger.error(f"Linear API returned errors: {data['errors']}")
            return None
        
        issue = data.get('data', {}).get('issue')
        
        if issue:
            return {
                'id': issue['id'],
                'title': issue['title'],
                'description': issue.get('description', ''),
                'identifier': issue.get('identifier', ''),
                'priority': issue.get('priority', 0),
                'created_at': issue.get('createdAt', ''),
                'updated_at': issue.get('updatedAt', ''),
                'state': issue.get('state', {})
            }
        
        return None
        
    except Exception as e:
        logger.error(f"Error getting task details from Linear: {e}")
        return None

def add_comment_to_task(task_id: str, comment_text: str) -> bool:
    """
    Add a comment to a Linear task.
    Returns True if successful, False otherwise.
    """
    try:
        mutation = """
        mutation CommentCreate($input: CommentCreateInput!) {
          commentCreate(input: $input) {
            success
            comment {
              id
              body
            }
          }
        }
        """
        
        variables = {
            'input': {
                'issueId': task_id,
                'body': comment_text
            }
        }
        
        response = requests.post(
            LINEAR_API_URL,
            json={
                'query': mutation,
                'variables': variables
            },
            headers=get_headers(),
            timeout=30
        )
        
        if response.status_code != 200:
            logger.error(f"Linear API request failed with status {response.status_code}: {response.text}")
            return False
        
        data = response.json()
        
        if 'errors' in data:
            logger.error(f"Linear API returned errors when adding comment: {data['errors']}")
            return False
        
        result = data.get('data', {}).get('commentCreate', {})
        
        if result.get('success'):
            logger.info(f"Successfully added comment to Linear task: {task_id}")
            return True
        else:
            logger.error(f"Failed to add comment to Linear task: {task_id}")
            return False
            
    except Exception as e:
        logger.error(f"Error adding comment to Linear task: {e}")
        return False

def test_linear_connection() -> bool:
    """
    Test the connection to Linear API.
    Returns True if successful, False otherwise.
    """
    try:
        query = """
        {
          viewer {
            id
            name
            email
          }
        }
        """
        
        response = requests.post(
            LINEAR_API_URL,
            json={'query': query},
            headers=get_headers(),
            timeout=30
        )
        
        if response.status_code != 200:
            logger.error(f"Linear API connection test failed with status {response.status_code}: {response.text}")
            if response.status_code == 400:
                logger.error("Status 400: Bad Request - This usually means the LINEAR_API_KEY is invalid or the request format is wrong")
            elif response.status_code == 401:
                logger.error("Status 401: Unauthorized - Check your LINEAR_API_KEY")
            elif response.status_code == 403:
                logger.error("Status 403: Forbidden - Your API key may not have the required permissions")
            return False
        
        data = response.json()
        
        if 'errors' in data:
            logger.error(f"Linear API connection test returned errors: {data['errors']}")
            return False
        
        viewer = data.get('data', {}).get('viewer')
        if viewer:
            logger.info(f"Linear API connection successful. User: {viewer.get('name', viewer.get('email', 'Unknown'))}")
            return True
        
        return False
        
    except Exception as e:
        logger.error(f"Error testing Linear API connection: {e}")
        return False

if __name__ == "__main__":
    # Test the Linear API connection
    if test_linear_connection():
        print("✅ Linear API connection successful")
        tasks = fetch_assigned_tasks()
        print(f"Found {len(tasks)} assigned tasks")
        for task in tasks:
            print(f"- {task['title']} ({task['id']})")
    else:
        print("❌ Linear API connection failed") 