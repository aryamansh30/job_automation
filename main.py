#!/usr/bin/env python3
"""
Job Application Automation Tool
Main entry point for the application
"""

import sys
import os
import time
import argparse
from pathlib import Path
from datetime import datetime
from colorama import init, Fore, Style
from loguru import logger

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from src.core.application_manager import ApplicationManager
from src.utils.config_loader import ConfigLoader
from src.utils.database import DatabaseManager

# Initialize colorama for cross-platform colored output
init(autoreset=True)

def print_banner():
    """Display application banner"""
    banner = f"""
{Fore.CYAN}╔══════════════════════════════════════════════════════════════╗
║                                                              ║
║     {Fore.YELLOW}🚀 Job Application Automation Tool 🚀{Fore.CYAN}                   ║
║                                                              ║
║     {Fore.GREEN}Automate Your Internship Applications{Fore.CYAN}                   ║
║                                                              ║
╚══════════════════════════════════════════════════════════════╝{Style.RESET_ALL}
"""
    print(banner)

def setup_logging(config):
    """Configure logging based on config settings"""
    log_level = config.get('logging', {}).get('level', 'INFO')
    log_dir = Path(config.get('logging', {}).get('log_directory', './logs'))
    
    # Create log directory if it doesn't exist
    log_dir.mkdir(parents=True, exist_ok=True)
    
    # Configure logger
    logger.remove()  # Remove default handler
    
    # Console logging
    logger.add(
        sys.stderr,
        level=log_level,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan> - <level>{message}</level>"
    )
    
    # File logging
    if config.get('logging', {}).get('save_to_file', True):
        log_file = log_dir / f"job_automation_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
        logger.add(
            log_file,
            level=log_level,
            format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} - {message}",
            rotation="100 MB",
            retention="7 days"
        )
        logger.info(f"Logging to file: {log_file}")

def validate_environment():
    """Check if all required components are installed"""
    print(f"{Fore.YELLOW}Checking environment...{Style.RESET_ALL}")
    
    # Check for Chrome/Chromium
    chrome_paths = [
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
        "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    ]
    
    chrome_found = any(Path(path).exists() for path in chrome_paths)
    if not chrome_found:
        logger.warning("Chrome/Chromium not found. Please install Chrome browser.")
        return False
    
    # Check for Ollama (optional)
    try:
        import ollama
        ollama_available = True
        logger.info("✓ Ollama integration available")
    except ImportError:
        ollama_available = False
        logger.warning("Ollama not available. AI-assisted form filling disabled.")
    
    print(f"{Fore.GREEN}✓ Environment check complete{Style.RESET_ALL}")
    return True

def main():
    """Main application entry point"""
    parser = argparse.ArgumentParser(description='Job Application Automation Tool')
    parser.add_argument(
        '--config',
        type=str,
        default='config.yaml',
        help='Path to configuration file (default: config.yaml)'
    )
    parser.add_argument(
        '--mode',
        type=str,
        choices=['google', 'intern-list', 'both', 'test'],
        default='both',
        help='Application mode (default: both)'
    )
    parser.add_argument(
        '--max-apps',
        type=int,
        default=None,
        help='Override maximum applications per day'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Run without actually submitting applications'
    )
    parser.add_argument(
        '--resume',
        action='store_true',
        help='Resume from last session'
    )
    
    args = parser.parse_args()
    
    # Print banner
    print_banner()
    
    # Load configuration
    print(f"{Fore.YELLOW}Loading configuration...{Style.RESET_ALL}")
    config = ConfigLoader.load(args.config)
    
    if not config:
        print(f"{Fore.RED}Failed to load configuration. Please check config.yaml{Style.RESET_ALL}")
        return 1
    
    # Override config with command line arguments
    if args.max_apps:
        config['settings']['max_applications_per_day'] = args.max_apps
    
    # Setup logging
    setup_logging(config)
    logger.info("Application started")
    
    # Validate environment
    if not validate_environment():
        return 1
    
    # Initialize database
    print(f"{Fore.YELLOW}Initializing database...{Style.RESET_ALL}")
    db = DatabaseManager('job_applications.db')
    db.initialize()
    
    # Create application manager
    app_manager = ApplicationManager(config, db, dry_run=args.dry_run)
    
    # Start automation based on mode
    try:
        if args.mode == 'test':
            print(f"{Fore.CYAN}Running in test mode...{Style.RESET_ALL}")
            app_manager.test_setup()
        else:
            print(f"{Fore.GREEN}Starting automation in {args.mode} mode...{Style.RESET_ALL}")
            
            if args.resume:
                app_manager.resume_session()
            
            if args.mode in ['google', 'both']:
                google_url = input(f"{Fore.YELLOW}Enter Google Jobs search URL (or press Enter for default): {Style.RESET_ALL}").strip()
                if not google_url:
                    google_url = "https://www.google.com/search?q=(site:myworkdayjobs.com+OR+site:greenhouse.io+OR+site:lever.co+OR+site:icims.com)+(Software+Intern)&tbs=qdr:d"
                
                app_manager.process_google_jobs(google_url)
            
            if args.mode in ['intern-list', 'both']:
                # Determine default CSV path from config, if available
                default_csv = None
                try:
                    default_csv = config.get('scrapers', {}).get('intern_list', {}).get('csv_path')
                except AttributeError:
                    default_csv = None

                if default_csv:
                    prompt = f"Enter path to CSV file for Intern List jobs (or press Enter for default: {default_csv}): "
                else:
                    prompt = "Enter path to CSV file for Intern List jobs (or press Enter for default: data/intern_list_jobs.csv): "
                
                csv_input = input(f"{Fore.YELLOW}{prompt}{Style.RESET_ALL}").strip()
                
                if csv_input:
                    intern_list_source = csv_input
                else:
                    intern_list_source = default_csv or "data/intern_list_jobs.csv"
                
                logger.info(f"Using Intern List CSV source: {intern_list_source}")
                app_manager.process_intern_list(intern_list_source)
            
            # Display summary
            app_manager.display_summary()
            
    except KeyboardInterrupt:
        print(f"\n{Fore.YELLOW}Application interrupted by user{Style.RESET_ALL}")
        logger.info("Application interrupted by user")
    except Exception as e:
        print(f"{Fore.RED}Error: {str(e)}{Style.RESET_ALL}")
        logger.error(f"Application error: {str(e)}", exc_info=True)
        return 1
    finally:
        # Cleanup
        app_manager.cleanup()
        db.close()
    
    print(f"{Fore.GREEN}✓ Application completed successfully{Style.RESET_ALL}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
