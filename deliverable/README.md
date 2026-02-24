```markdown
# NEAR Coding Challenge Platform

A competitive coding challenge platform where participants compete to solve programming challenges within 60 minutes for a 1,000 NEAR token prize pool.

## Features

- **60-Minute Countdown Timer**: Real-time competition timer with automatic end detection
- **In-Browser Code Editor**: Syntax-highlighted code editor for JavaScript solutions
- **Multiple Challenges**: Three difficulty levels (Easy, Medium, Hard) with different point values
- **Test Case Validation**: Automatic validation of code against predefined test cases
- **Real-Time Leaderboard**: Live rankings based on score and submission time
- **Auto-Save**: Automatic saving of code and submissions to localStorage
- **Prize Pool Display**: Prominent 1,000 NEAR prize pool indicator
- **Participant Registration**: Simple registration system with unique usernames

## Technology Stack

- **HTML5**: Structure and layout
- **CSS3**: Styling and responsive design
- **JavaScript**: Core functionality and logic
- **localStorage**: Data persistence (participant data, submissions, leaderboard)

## Setup Instructions

### Quick Start

1. Download or clone the project files
2. Open `index.html` in a modern web browser (Chrome, Firefox, Safari, Edge)
3. No server or build process required - runs entirely in the browser

### File Structure

```
project/
├── index.html    # Main application file (includes HTML, CSS, and JavaScript)
└── README.md     # This file
```

## Usage Guide

### For Participants

1. **Registration**
   - Enter a unique username (3-20 characters)
   - Click "Register" to join the competition
   - Registration is only available before or at the start of the competition

2. **Solving Challenges**
   - Select a challenge from the list (Easy, Medium, or Hard)
   - Read the problem description and requirements
   - Write your JavaScript solution in the code editor
   - Use the provided function signature
   - Click "Run Tests" to validate your solution
   - Submit successfully passing solutions to earn points

3. **Scoring System**
   - **Easy**: 100 points per challenge
   - **Medium**: 250 points per challenge
   - **Hard**: 500 points per challenge
   - Bonus: Earlier submissions break ties on the leaderboard
   - Multiple submissions allowed, but only first successful submission counts

4. **Code Requirements**
   - Solutions must be written in JavaScript
   - Must use the exact function name specified in the challenge
   - Must pass all test cases to be accepted
   - Code is auto-saved every 5 seconds

### Competition Rules

1. **Time Limit**: 60 minutes from competition start
2. **Submission Window**: Submissions only accepted during active competition time
3. **Code Validation**: All test cases must pass for a valid submission
4. **Fair Play**: One account per participant
5. **Ranking**: Based on total score, with submission time as tiebreaker
6. **Auto-Save**: Work is automatically saved to prevent data loss

## Prize Distribution

### Total Prize Pool: 1,000 NEAR

**Distribution:**
- 🥇 **1st Place**: 500 NEAR (50%)
- 🥈 **2nd Place**: 300 NEAR (30%)
- 🥉 **3rd Place**: 200 NEAR (20%)

**Prize Claiming:**
- Winners will be determined at competition end based on final leaderboard
- Prize distribution details will be announced after competition closes
- NEAR wallet address required for prize transfer

## Challenge Descriptions

### Easy Challenges (100 points each)

1. **Sum of Two Numbers**
   - Add two numbers and return the result
   - Basic arithmetic operation

2. **Reverse String**
   - Reverse the characters in a string
   - String manipulation practice

3. **Find Maximum**
   - Find the largest number in an array
   - Array traversal basics

### Medium Challenges (250 points each)

1. **Palindrome Check**
   - Determine if a string reads the same forwards and backwards
   - Ignore spaces and capitalization

2. **Array Deduplication**
   - Remove duplicate values from an array
   - Return unique values in original order

3. **Factorial Calculator**
   - Calculate factorial of a number
   - Handle edge cases (0, 1, negative)

### Hard Challenges (500 points each)

1. **Fibonacci Sequence**
   - Generate Fibonacci sequence up to n numbers
   - Efficient algorithm required

2. **Anagram Grouping**
   - Group strings that are anagrams of each other
   - Return array of grouped anagrams

3. **Binary Search**
   - Implement binary search on sorted array
   - Return index of target or -1

## Technical Details

### Data Storage

All data is stored in browser localStorage:
- `competitionStart`: Timestamp of competition start
- `currentUser`: Currently logged-in participant
- `participants`: Array of registered participants
- `submissions`: All challenge submissions
- `leaderboard`: Current standings
- `savedCode`: Auto-saved code for current challenge

### Browser Compatibility

- Chrome 90+
- Firefox 88+
- Safari 14+
- Edge 90+

### Known Limitations

- Data persists only in the same browser/device
- Clearing browser data will reset competition state
- No server-side validation or synchronization
- Single-device competition (no cross-device sync)

## Development

### Customization

To modify challenges:
1. Open `index.html`
2. Locate the `challenges` array in the JavaScript section
3. Add/modify challenge objects with:
   - `id`: Unique identifier
   - `title`: Challenge name
   - `difficulty`: "easy", "medium", or "hard"
   - `points`: Point value
   - `description`: Problem statement
   - `functionName`: Expected function name
   - `testCases`: Array of input/output pairs

### Resetting Competition

To reset all data:
1. Open browser Developer Tools (F12)
2. Go to Console tab
3. Run: `localStorage.clear()`
4. Refresh the page

## Support

For issues or questions:
- Check browser console for error messages
- Ensure JavaScript is enabled
- Try a different modern browser
- Clear localStorage and restart competition

## License

This project is provided as-is for educational and competitive programming purposes.

## Acknowledgments

Built for the NEAR Protocol community to promote coding education and blockchain adoption.

---

**Good luck and happy coding! 🚀**
```