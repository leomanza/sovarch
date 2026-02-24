```python
#!/usr/bin/env python3

import argparse
import sys
import requests
from bs4 import BeautifulSoup
from urllib.parse import quote_plus, urljoin
import time


class OracleScavenger:
    """A web scraping tool that searches for information across multiple sources."""
    
    def __init__(self, timeout=10):
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
    
    def search_wikipedia(self, query):
        """Search Wikipedia for the given query."""
        try:
            search_url = f"https://en.wikipedia.org/wiki/{quote_plus(query.replace(' ', '_'))}"
            
            response = self.session.get(search_url, timeout=self.timeout)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.content, 'html.parser')
            
            # Extract the first paragraph with actual content
            content_div = soup.find('div', {'id': 'mw-content-text'})
            if not content_div:
                return None
            
            paragraphs = content_div.find_all('p', recursive=True)
            for para in paragraphs:
                text = para.get_text().strip()
                if len(text) > 50:  # Skip short paragraphs
                    return {
                        'source': 'Wikipedia',
                        'url': search_url,
                        'title': soup.find('h1', {'id': 'firstHeading'}).get_text() if soup.find('h1', {'id': 'firstHeading'}) else query,
                        'content': text[:500] + ('...' if len(text) > 500 else '')
                    }
            
            return None
            
        except requests.exceptions.RequestException as e:
            print(f"Error searching Wikipedia: {e}", file=sys.stderr)
            return None
        except Exception as e:
            print(f"Unexpected error with Wikipedia: {e}", file=sys.stderr)
            return None
    
    def search_duckduckgo(self, query):
        """Search DuckDuckGo for the given query."""
        try:
            search_url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
            
            response = self.session.get(search_url, timeout=self.timeout)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.content, 'html.parser')
            
            results = []
            result_divs = soup.find_all('div', class_='result', limit=3)
            
            for div in result_divs:
                title_tag = div.find('a', class_='result__a')
                snippet_tag = div.find('a', class_='result__snippet')
                
                if title_tag and snippet_tag:
                    results.append({
                        'source': 'DuckDuckGo',
                        'title': title_tag.get_text().strip(),
                        'url': title_tag.get('href', 'N/A'),
                        'content': snippet_tag.get_text().strip()
                    })
            
            return results if results else None
            
        except requests.exceptions.RequestException as e:
            print(f"Error searching DuckDuckGo: {e}", file=sys.stderr)
            return None
        except Exception as e:
            print(f"Unexpected error with DuckDuckGo: {e}", file=sys.stderr)
            return None
    
    def search_all(self, query, sources=None):
        """Search all available sources for the query."""
        if sources is None:
            sources = ['wikipedia', 'duckduckgo']
        
        results = []
        
        if 'wikipedia' in sources:
            print("Searching Wikipedia...", file=sys.stderr)
            wiki_result = self.search_wikipedia(query)
            if wiki_result:
                results.append(wiki_result)
            time.sleep(0.5)  # Be polite with requests
        
        if 'duckduckgo' in sources:
            print("Searching DuckDuckGo...", file=sys.stderr)
            ddg_results = self.search_duckduckgo(query)
            if ddg_results:
                results.extend(ddg_results)
            time.sleep(0.5)
        
        return results


def format_result(result, index=None):
    """Format a single result for display."""
    output = []
    
    if index is not None:
        output.append(f"\n{'='*80}")
        output.append(f"Result #{index}")
        output.append('='*80)
    
    output.append(f"Source: {result['source']}")
    output.append(f"Title: {result['title']}")
    output.append(f"URL: {result['url']}")
    output.append(f"\nContent:\n{result['content']}")
    
    return '\n'.join(output)


def main():
    parser = argparse.ArgumentParser(
        description='Oracle Scavenger - Search for information across multiple sources',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py "Python programming"
  python main.py "Albert Einstein" --sources wikipedia
  python main.py "climate change" --limit 5
  python main.py "machine learning" --timeout 15
        """
    )
    
    parser.add_argument(
        'query',
        type=str,
        help='Search query to find information about'
    )
    
    parser.add_argument(
        '-s', '--sources',
        nargs='+',
        choices=['wikipedia', 'duckduckgo'],
        default=['wikipedia', 'duckduckgo'],
        help='Sources to search (default: all)'
    )
    
    parser.add_argument(
        '-l', '--limit',
        type=int,
        default=5,
        help='Maximum number of results to display (default: 5)'
    )
    
    parser.add_argument(
        '-t', '--timeout',
        type=int,
        default=10,
        help='Request timeout in seconds (default: 10)'
    )
    
    parser.add_argument(
        '-v', '--verbose',
        action='store_true',
        help='Enable verbose output'
    )
    
    args = parser.parse_args()
    
    # Validate arguments
    if not args.query.strip():
        print("Error: Query cannot be empty", file=sys.stderr)
        sys.exit(1)
    
    if args.limit < 1:
        print("Error: Limit must be at least 1", file=sys.stderr)
        sys.exit(1)
    
    if args.timeout < 1:
        print("Error: Timeout must be at least 1 second", file=sys.stderr)
        sys.exit(1)
    
    # Create scavenger instance
    scavenger = OracleScavenger(timeout=args.timeout)
    
    # Print search info
    print(f"\nOracle Scavenger - Searching for: '{args.query}'")
    print(f"Sources: {', '.join(args.sources)}")
    print()
    
    try:
        # Perform search
        results = scavenger.search_all(args.query, sources=args.sources)
        
        if not results:
            print("\nNo results found. Try a different query or check your internet connection.")
            sys.exit(0)
        
        # Display results
        print(f"\nFound {len(results)} result(s):\n")
        
        for i, result in enumerate(results[:args.limit], 1):
            print(format_result(result, i))
        
        if len(results) > args.limit:
            print(f"\n(Showing {args.limit} of {len(results)} results)")
        
        print("\n" + "="*80)
        print("Search completed successfully!")
        
    except KeyboardInterrupt:
        print("\n\nSearch interrupted by user.", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        print(f"\nUnexpected error: {e}", file=sys.stderr)
        if args.verbose:
            import traceback
            traceback.print_exc()
        sys.exit(1)


if __name__ == '__main__':
    main()
```
```