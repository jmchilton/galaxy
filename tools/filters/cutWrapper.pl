#!/usr/bin/env perl

use strict;
use warnings;

my @columns = ();
my $del = "";
my $start = 0;
my $end = 0;
my $i = 0;
my $skipped_lines = 0;

# a wrapper for cut for use in galaxy
# cutWrapper.pl [filename] [columns] [delim] [output] [lines starting with #: discard, header or data]

die "Check arguments\n" unless @ARGV == 5;

$ARGV[1] =~ s/\s+//g;
foreach ( split /,/, $ARGV[1] ) {
  if (m/^c\d{1,}$/i) {
    push (@columns, $_);
    $columns[@columns-1] =~s/c//ig;
  } elsif (m/^c\d{1,}-c\d{1,}$/i) {
    ($start, $end)  = split(/-/, $_);
    $start =~ s/c//ig;
    $end =~ s/c//ig;
    for $i ($start .. $end) {
       push (@columns, $i);
    }
  }
}

die "No columns specified, columns are not preceded with 'c', or commas are not used to separate column numbers: $ARGV[1]\n" if @columns == 0;

my $column_delimiters_href = {
  'T' => q{\t},
  'C' => ",",
  'D' => "-",
  'U' => "_",
  'P' => q{\|},
  'Dt' => q{\.},
  'Sp' => q{\s+}
};

$del = $column_delimiters_href->{$ARGV[2]};
my $hash_lines = $ARGV[4];

open (OUT, ">$ARGV[3]") or die "Cannot create $ARGV[3]:$!\n";
open (IN,  "<$ARGV[0]") or die "Cannot open $ARGV[0]:$!\n";

while (my $line=<IN>) {
   chomp($line);
   my $prefix = "";
   if ($hash_lines ne "data" && $line =~ /^#/) {
     if ($hash_lines eq "discard") {
       $skipped_lines++;
       next;
     }
     # split the column names without the #, which goes back in front of the result
     $line =~ s/^(#+ *)//;
     $prefix = $1;
   }
   my @in = split(/$del/, $line);
   # with a # and a single column, the line is a comment and is kept as it is
   my @out = $prefix && @in < 2 ? ($line) : map { $in[$_-1] // "." } @columns;
   print OUT $prefix, join("\t",@out), "\n";
}

close IN;

close OUT;

# on stdout: output on stderr would fail the job
print "Skipped $skipped_lines line(s) starting with #\n" if $skipped_lines;
