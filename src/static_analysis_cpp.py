import os
import sys

from src import sa_utils as utils


def append_issue(is_note, per_issue_string, new_line, list_of_issues):
    if not is_note:
        if len(per_issue_string) > 0 and (per_issue_string not in list_of_issues):
            list_of_issues.append(per_issue_string)
        per_issue_string = new_line
    else:
        per_issue_string += new_line

    return per_issue_string


def create_comment_for_output(
    tool_output, prefix, files_changed_in_pr, output_to_console
):
    """
    Generates a comment for a GitHub pull request based on the tool output.

    Parameters:
        tool_output (str): The tool output to parse.
        prefix (str): The prefix to look for in order to identify issues.
        files_changed_in_pr (dict): A dictionary containing the files that were
            changed in the pull request and the lines that were modified.
        output_to_console (bool): Whether or not to output the results to the console.

    Returns:
        tuple: A tuple containing the generated comment and the number of issues found.
    """
    list_of_issues = []
    per_issue_string = ""
    was_note = False

    for line in tool_output:
        if line.startswith(prefix) and not utils.is_excluded_dir(line):
            diagnostic = utils.extract_info(line, prefix)
            if diagnostic is None:
                continue
            (
                file_path,
                is_note,
                file_line_start,
                file_line_end,
                issue_description,
            ) = diagnostic

            if not utils.is_part_of_pr_changes(
                file_path, file_line_start, files_changed_in_pr
            ):
                continue

            # In case where we only output to console, skip the next part
            if output_to_console:
                per_issue_string = append_issue(
                    is_note, per_issue_string, line, list_of_issues
                )
                continue

            per_issue_string, description = utils.generate_description(
                is_note,
                was_note,
                file_line_start,
                issue_description,
                per_issue_string,
            )
            was_note = is_note
            new_line = utils.generate_output(
                is_note,
                (prefix, file_path),
                file_line_start,
                file_line_end,
                description,
            )

            if utils.check_for_char_limit(new_line):
                per_issue_string = append_issue(
                    is_note, per_issue_string, new_line, list_of_issues
                )
                utils.CURRENT_COMMENT_LENGTH += len(new_line)

            else:
                utils.CURRENT_COMMENT_LENGTH = utils.COMMENT_MAX_SIZE
                break

    # Append any unprocessed issues
    if len(per_issue_string) > 0 and (per_issue_string not in list_of_issues):
        list_of_issues.append(per_issue_string)

    output_string = "\n".join(list_of_issues)

    utils.debug_print(f"\nFinal output_string = \n{output_string}\n")

    return output_string, len(list_of_issues)


def read_files_and_parse_results():
    """Parse each enabled analyzer's diagnostics using the same PR selection."""
    parser = utils.create_common_input_vars_parser()
    parser.add_argument("-cc", "--cppcheck", required=True)
    parser.add_argument("-ct", "--clangtidy", required=True)
    parser.add_argument(
        "--iwyu", help="Clang-formatted include-what-you-use diagnostics"
    )
    parser.add_argument("--cppcheck-status", type=int, default=0)
    parser.add_argument("--clang-status", type=int, default=0)
    parser.add_argument("--iwyu-status", type=int, default=0)
    args = parser.parse_args()
    if args.fork_repository == "true":
        utils.REPO_NAME = os.getenv("INPUT_PR_REPO")

    output_to_console = args.output_to_console == "true"
    files_changed_in_pr = {}
    if utils.ONLY_PR_CHANGES == "true":
        files_changed_in_pr = utils.get_changed_files(args.common, args.head)

    outputs = [
        ("Cppcheck", args.cppcheck, args.cppcheck_status),
        ("Clang-Tidy", args.clangtidy, args.clang_status),
    ]
    if args.iwyu:
        outputs.append(("include-what-you-use", args.iwyu, args.iwyu_status))
        # Reserve space for the additional heading and divider in the PR comment.
        if not output_to_console:
            utils.CURRENT_COMMENT_LENGTH += 256

    results = {}
    for tool, filename, status in outputs:
        with open(filename, encoding="utf-8") as file:
            if utils.VERBOSE:
                utils.debug_print(f"{tool} result:\n{file.read()}")
                file.seek(0)
            comment, count = create_comment_for_output(
                file, utils.WORK_DIR, files_changed_in_pr, output_to_console
            )
        if status and not count:
            raise SystemExit(
                f"{tool} exited with status {status}. See the tool output above."
            )
        results[tool.lower()] = (comment, count)

    return results, output_to_console


def prepare_comment_body(results):
    """Format the nonempty analyzer results as collapsible PR sections."""
    if not any(count for _, count in results.values()):
        full_comment_body = (
            '## <p align="center"><b> :white_check_mark:'
            f"{utils.COMMENT_TITLE} - no issues found! :white_check_mark: </b></p>"
        )
    else:
        full_comment_body = (
            f'## <p align="center"><b> :zap: {utils.COMMENT_TITLE} :zap: </b></p> \n\n'
        )
        sections = {}
        for tool, (comment, count) in results.items():
            if not count:
                continue
            sections[tool] = (
                f"<details> <summary> <b> :red_circle: {tool} found "
                f"{count} {'issues' if count > 1 else 'issue'}!"
                " Click here to see details. </b> </summary> <br>"
                f"{comment} </details>"
            )
        # Keep the existing divider after the cppcheck section.
        divider = "\n\n *** \n"
        full_comment_body += sections.pop("cppcheck", "") + divider
        full_comment_body += divider.join(
            section + "<br>\n" for section in sections.values()
        )

    if utils.CURRENT_COMMENT_LENGTH == utils.COMMENT_MAX_SIZE:
        full_comment_body += f"\n```diff\n{utils.MAX_CHAR_COUNT_REACHED}\n```"

    utils.debug_print(
        f"Repo={utils.REPO_NAME} pr_num={utils.PR_NUM} comment_title={utils.COMMENT_TITLE}"
    )
    return full_comment_body


def main():
    results, output_to_console = read_files_and_parse_results()
    issues_found = any(count for _, count in results.values())
    if not output_to_console:
        utils.create_or_edit_comment(prepare_comment_body(results))
    elif issues_found:
        print("##[error] Issues found!\n")
        for tool, (comment, count) in results.items():
            if count:
                print(f"\u001b[31m{tool} results: {comment}")

    return int(issues_found)


if __name__ == "__main__":
    sys.exit(main())
